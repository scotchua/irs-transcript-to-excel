#!/usr/bin/env python3
"""
Firm-wide batch run.

Staff save each client's transcripts in that client's own folder inside the
inbox. The batch run processes every client and tax year it finds, writes one
workbook per client and year to the outbox, and writes a roll-up workbook that
lists every client with what needs attention.

  INBOX/
    Smith, John/          W&I transcript(s), plus the return transcript if you have it
    Jones LLC owners/     a spouse's W&I goes in the same folder for a joint return
  OUTBOX/
    Roll-up.xlsx          one row per client and year, worst first
    Smith, John/Smith, John 2025 transcript.xlsx
    _exception-reports/   shareable, no client data; used when no folder is set for them

Usage:
  python scripts/batch_run.py                       folders from reference/batch.yaml
  python scripts/batch_run.py --inbox X --outbox Y
  python scripts/batch_run.py --force               reprocess even if nothing changed
  python scripts/batch_run.py --quiet               for a scheduled task: no pause, short output

A client and year is skipped when its transcripts have the same contents as last
time and its workbook is newer, so a nightly run only does new work. Input files are never moved
or changed. Runs entirely locally. Nothing is uploaded.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from openpyxl import Workbook  # noqa: E402
from openpyxl.formatting.rule import FormulaRule  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

from pipeline import TRANSCRIPT_SUFFIXES, classify, file_digest, process  # noqa: E402
from resources import (INTERRUPTED, app_version, print_anything, resource_path, settings,  # noqa: E402
                       update_interrupted)
from transcript_parse import sanitize  # noqa: E402

CACHE_NAME = ".rollup-cache.json"
LOCK_NAME = ".batch.lock"
LOCK_STALE_SECONDS = 6 * 3600


def _config(args) -> tuple[Path, Path]:
    inbox, outbox = args.inbox, args.outbox
    if not (inbox and outbox):
        cfg_path = resource_path("reference", "batch.yaml")
        if cfg_path.exists():
            import yaml
            cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
            inbox = inbox or cfg.get("inbox")
            outbox = outbox or cfg.get("outbox")
    if not (inbox and outbox):
        raise SystemExit(
            "No inbox and outbox set. Either pass --inbox and --outbox, or copy "
            "reference/batch.yaml.example to reference/batch.yaml and fill in both folders.")
    return Path(inbox).expanduser(), Path(outbox).expanduser()


def _safe_name(s: str) -> str:
    bad = '<>:"/\\|?*'
    return "".join("_" if c in bad or ord(c) < 32 else c for c in s).strip().rstrip(".") or "client"


def _acquire_lock(outbox: Path) -> Path | None:
    lock = outbox / LOCK_NAME
    if lock.exists() and time.time() - lock.stat().st_mtime < LOCK_STALE_SECONDS:
        return None
    lock.write_text(f"{os.getpid()} {datetime.now().isoformat()}", encoding="utf-8")
    return lock


def _row_from(client: str, year: str | None, res: dict | None, err: str | None,
              files: list[Path], has_return: bool) -> dict:
    if err:
        return {"client": client, "year": year or "", "status": "ERROR", "error": err,
                "files": len(files), "has_return": "Yes" if has_return else "No"}
    rc = res["recon"]
    sm = rc["summary"] if rc and rc.get("compared") else None
    attention = []
    if res["stray_count"]:
        attention.append(f"{res['stray_count']} amount(s) not placed in any box")
    if res["unknown_forms"]:
        attention.append("unknown form type: " + ", ".join(res["unknown_forms"]))
    if sm and sm["problems"]:
        attention.append(f"Return Match: {sm['problems']} item(s), {sm['high']} high")
    if sm and sm["not_found"]:
        attention.append(f"Return Match: {sm['not_found']} item(s) could not be compared, because the "
                         "return transcript line was not found")
    if res["warnings"]:
        more = f" (and {len(res['warnings']) - 1} more on the Source Log)" if len(res["warnings"]) > 1 else ""
        attention.append("CHECK: " + res["warnings"][0][:200] + more)
    if rc and not rc.get("compared"):
        attention.append("return transcript not compared")
    if rc and rc.get("warnings"):
        attention.append("Return Match warning: " + rc["warnings"][0][:90])
    return {
        "client": client, "year": year or "", "files": len(files),
        "has_return": "Yes" if has_return else "No",
        "status": "Needs attention" if attention else "OK",
        "attention": "; ".join(attention),
        "records": res["records"], "capital_transactions": res["capital_transactions"],
        "capital_proceeds": res["capital_proceeds"], "fed_withheld": res["fed_withheld"],
        "flagged": res["flagged"], "unmapped_labels": res["unmapped_labels"],
        "stray_total": res["stray_total"],
        "rm_problems": sm["problems"] if sm else "", "rm_high": sm["high"] if sm else "",
        "rm_short_high": sm["short_total_high"] if sm else "",
        "rm_withholding": sm["withholding_status"] if sm else "",
        "workbook": str(res["out"]),
        "processed": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "version": app_version(),
    }


def _fingerprint(path: Path) -> list:
    try:
        return [path.name, file_digest(path)]
    except OSError:                     # locked or unreadable; it is reported, not fatal
        return [path.name, "could not be opened"]


def _pct(rel: str) -> str:
    """Percent-encode a relative link the way Excel writes one (spaces become %20)."""
    keep = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~/")
    return "".join(ch if ch in keep else "".join(f"%{b:02X}" for b in ch.encode("utf-8")) for ch in rel)


COLUMNS = [
    ("client", "Client", 30), ("year", "Tax year", 9), ("status", "Status", 16),
    ("attention", "What needs attention", 60), ("has_return", "Return transcript", 10),
    ("rm_problems", "Return Match items", 10), ("rm_high", "High severity", 9),
    ("rm_short_high", "IRS has more, high severity ($)", 16), ("rm_withholding", "Withholding check", 24),
    ("records", "Info returns", 9), ("capital_transactions", "1099-B/DA sales", 10),
    ("capital_proceeds", "Sale proceeds", 15), ("fed_withheld", "Fed withholding (IRS)", 15),
    ("flagged", "Flagged records", 9), ("unmapped_labels", "Unmapped labels", 9),
    ("stray_total", "Amounts not placed in any box ($)", 14), ("files", "Files", 6),
    ("processed", "Last processed", 16), ("version", "Tool version", 9), ("workbook", "Workbook", 50),
    ("error", "Error", 50),
]
MONEY_COLS = {"capital_proceeds", "fed_withheld", "stray_total", "rm_short_high"}


def _write_rollup(rows: list[dict], path: Path) -> Path:
    s = settings()
    accent = str(s["accent_color"]).lstrip("#")
    wb = Workbook()
    ws = wb.active
    ws.title = "Roll-up"
    ws["A1"] = f"Transcript roll-up, {datetime.now().strftime('%Y-%m-%d %H:%M')}"
    ws["A1"].font = Font(name="Arial", size=13, bold=True)
    ws["A2"] = ("Contains client tax information. Keep it on the firm server. Draft for licensed "
                "review; a flag means look, not that a return is wrong.")
    ws["A2"].font = Font(name="Arial", size=9, italic=True)
    H = 4
    for i, (_k, name, w) in enumerate(COLUMNS, 1):
        c = ws.cell(row=H, column=i, value=name)
        c.font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=accent)
        c.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.row_dimensions[H].height = 42
    order = {"ERROR": 0, "Needs attention": 1, "OK": 2}
    rows = sorted(rows, key=lambda r: (order.get(r.get("status"), 3), -(r.get("rm_high") or 0)
                                       if isinstance(r.get("rm_high"), int) else 0,
                                       r["client"].lower(), str(r.get("year"))))
    for rn, r in enumerate(rows, H + 1):
        for i, (k, _n, _w) in enumerate(COLUMNS, 1):
            v = r.get(k, "")
            c = ws.cell(row=rn, column=i, value=sanitize(v)[0] if isinstance(v, str) else v)
            c.font = Font(name="Arial", size=10)
            if k in MONEY_COLS and isinstance(v, (int, float)):
                c.number_format = '$#,##0.00;($#,##0.00);-'
            if k == "workbook" and v:
                # Relative to the roll-up, as Excel itself writes it, so the link works
                # whatever drive letter or share path each person sees.
                try:
                    link = _pct(Path(v).relative_to(path.parent).as_posix())
                except ValueError:   # workbook not under the roll-up's folder
                    link = Path(v).as_uri()
                c.value = sanitize(Path(v).name)[0]
                c.hyperlink = link
                c.font = Font(name="Arial", size=10, color="0563C1", underline="single")
            if k in ("attention", "error"):
                c.alignment = Alignment(wrap_text=True, vertical="top")
    last = H + max(len(rows), 1)
    rng = f"A{H + 1}:{get_column_letter(len(COLUMNS))}{last}"
    ws.conditional_formatting.add(rng, FormulaRule(formula=[f'$C{H + 1}="ERROR"'],
                                  fill=PatternFill("solid", fgColor="F8D7DA"), stopIfTrue=True))
    ws.conditional_formatting.add(rng, FormulaRule(formula=[f'$C{H + 1}="Needs attention"'],
                                  fill=PatternFill("solid", fgColor="FFF3CD"), stopIfTrue=True))
    ws.freeze_panes = f"B{H + 1}"
    ws.auto_filter.ref = f"A{H}:{get_column_letter(len(COLUMNS))}{last}"
    try:
        wb.save(path)
        return path
    except PermissionError:   # someone has it open in Excel
        alt = path.with_name(f"{path.stem} {datetime.now().strftime('%Y-%m-%d %H%M')}{path.suffix}")
        wb.save(alt)
        return alt


def run(inbox: Path, outbox: Path, force: bool = False, quiet: bool = False) -> dict:
    inbox, outbox = inbox.resolve(), outbox.resolve()
    if not inbox.is_dir():
        raise SystemExit(f"Inbox not found: {inbox}")
    outbox.mkdir(parents=True, exist_ok=True)
    if update_interrupted():
        raise SystemExit(INTERRUPTED)
    lock = _acquire_lock(outbox)
    if lock is None:
        raise SystemExit("Another batch run is in progress (outbox lock). Try again later.")
    reports_dir = outbox / "_exception-reports"
    cache_path = outbox / CACHE_NAME
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    except (OSError, ValueError):
        cache = {}
    stats = {"processed": 0, "skipped_current": 0, "errors": 0, "loose_files": [], "rows": [], "not_shared": 0}

    loose = [p for p in inbox.iterdir() if p.is_file() and p.suffix.lower() in TRANSCRIPT_SUFFIXES]
    stats["loose_files"] = [p.name for p in loose]

    try:
        for client_dir in sorted([p for p in inbox.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))],
                                 key=lambda p: p.name.lower()):
            client = client_dir.name
            files = sorted(p for p in client_dir.iterdir()
                           if p.is_file() and p.suffix.lower() in TRANSCRIPT_SUFFIXES)
            if not files:
                continue
            try:
                groups = classify(files)
            except Exception as e:
                stats["errors"] += 1
                stats["rows"].append(_row_from(client, None, None, f"{type(e).__name__}: {e}", files, False))
                continue
            for f, why in groups["skipped"]:
                if not quiet:
                    print(f"  {client}: skipped {f.name}: {why}")
            years = sorted({i["year"] or "unknown" for i in groups["wi"]})
            if not groups["wi"]:
                why = ["No Wage and Income transcript in this folder"]
                why += [f"{f.name}: {reason}" for f, reason in groups["skipped"]]
                if groups["returns"]:
                    why.append("a return transcript is here, but the Return Match also needs the W&I")
                stats["rows"].append({"client": client, "year": "", "status": "Needs attention",
                                      "attention": "; ".join(why),
                                      "files": len(files),
                                      "has_return": "Yes" if groups["returns"] else "No"})
                continue
            for r in groups["returns"]:
                if r["year"] not in years:
                    stats["rows"].append({
                        "client": client, "year": r["year"] or "", "status": "Needs attention",
                        "attention": f"Return transcript {r['path'].name} has no W&I transcript for the "
                                     "same year, so no Return Match was made",
                        "files": 1, "has_return": "Yes"})
            for year in years:
                wi = [i for i in groups["wi"] if (i["year"] or "unknown") == year]
                rets = [i for i in groups["returns"] if i["year"] == year]
                used = [i["path"] for i in wi + rets]
                out_dir = outbox / _safe_name(client)
                out = out_dir / f"{_safe_name(client)} {year} transcript.xlsx"
                key = f"{client}|{year}"
                newest = max(p.stat().st_mtime for p in used)
                # Skipped files count too: a scan added later must not hide behind an earlier OK.
                inputs = sorted(_fingerprint(p) for p in used + [f for f, _ in groups["skipped"]])
                fresh = (out.exists() and out.stat().st_mtime >= newest and key in cache
                         and cache[key].get("version") == app_version()
                         and cache[key].get("inputs") == inputs)
                if fresh and not force:
                    stats["skipped_current"] += 1
                    stats["rows"].append(cache[key]["row"])
                    continue
                try:
                    out_dir.mkdir(parents=True, exist_ok=True)
                    reports_dir.mkdir(parents=True, exist_ok=True)
                    res = process(wi, rets, out, report_dir=reports_dir)
                    stats["not_shared"] += res["shared"] is False
                    row = _row_from(client, year, res, None, used, bool(rets))
                    if groups["skipped"]:
                        extra = "; ".join(f"{f.name} not used: {r}" for f, r in groups["skipped"])
                        row["attention"] = "; ".join(x for x in (row.get("attention"), extra) if x)
                        row["status"] = "Needs attention"
                    stats["processed"] += 1
                    cache[key] = {"version": app_version(), "inputs": inputs, "row": row}
                    if not quiet:
                        print(f"  {client} {year}: {row['status']}"
                              + (f" ({row['attention']})" if row.get("attention") else ""))
                except Exception as e:
                    stats["errors"] += 1
                    row = _row_from(client, year, None, f"{type(e).__name__}: {e}", used, bool(rets))
                    if not quiet:
                        print(f"  {client} {year}: ERROR {type(e).__name__}: {e}")
                        traceback.print_exc(limit=2)
                stats["rows"].append(row)

        rollup = _write_rollup(stats["rows"], outbox / "Roll-up.xlsx")
        stats["rollup"] = rollup
        try:
            cache_path.write_text(json.dumps(cache, indent=1, default=str), encoding="utf-8")
        except OSError:
            pass
    finally:
        try:
            lock.unlink()
        except OSError:
            pass
    return stats


def main() -> int:
    print_anything()
    ap = argparse.ArgumentParser(description="Process every client folder in the transcript inbox.")
    ap.add_argument("--inbox")
    ap.add_argument("--outbox")
    ap.add_argument("--force", action="store_true", help="reprocess everything")
    ap.add_argument("--quiet", action="store_true", help="short output, for a scheduled task")
    args = ap.parse_args()
    inbox, outbox = _config(args)
    stats = run(inbox, outbox, force=args.force, quiet=args.quiet)
    attention = sum(1 for r in stats["rows"] if r.get("status") != "OK")
    line = (f"Batch done: {stats['processed']} processed, {stats['skipped_current']} unchanged, "
            f"{stats['errors']} error(s), {attention} client-year(s) need attention.")
    print(line)
    print(f"Roll-up: {stats['rollup']}")
    loose = ""
    if stats["loose_files"]:
        loose = (f"{len(stats['loose_files'])} file(s) sit loose in the inbox and were not processed. "
                 "Put each client's transcripts in that client's own folder.")
        print("  " + loose)
    if stats["not_shared"]:
        note = (f"{stats['not_shared']} exception report(s) could not be saved in the chosen folder. "
                "They are in the outbox, in _exception-reports.")
        print("  " + note)
        loose = f"{loose} {note}".strip()
    # One line per run, so whoever maintains the tool can see the nightly task is alive.
    try:
        errs = [f"{r['client']} {r.get('year') or ''}: {r['error']}".strip()
                for r in stats["rows"] if r.get("status") == "ERROR"]
        with open(outbox.resolve() / "_batch-log.txt", "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now():%Y-%m-%d %H:%M}  v{app_version()}  {line} {loose}".rstrip() + "\n")
            for e in errs:
                fh.write(f"    ERROR {e}\n")
    except OSError:
        pass
    return 1 if stats["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
