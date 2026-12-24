#!/usr/bin/env python3
"""
IRS transcript to Excel.

Runs on macOS and Windows with nothing but Python and three pure-Python packages.
No network calls. No document ever leaves the machine.

Usage:
  double-click run_mac.command or run_windows.bat      interactive, picks file(s)

  python scripts/run_transcript.py TRANSCRIPT [-o OUT.xlsx]
  python scripts/run_transcript.py WI.pdf RETURN.pdf      # adds the Return Match
  python scripts/run_transcript.py TRANSCRIPT --dump-labels
  python scripts/run_transcript.py TRANSCRIPT --dump-text > raw.txt
  python scripts/run_transcript.py DIRECTORY -o combined.xlsx   # all PDFs in folder

Runs entirely locally. Nothing is uploaded.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pipeline import TRANSCRIPT_SUFFIXES, classify, merge_wi, process  # noqa: E402
import resources  # noqa: E402
from resources import print_anything  # noqa: E402
from transcript_parse import extract_text  # noqa: E402


def main() -> int:
    print_anything()
    ap = argparse.ArgumentParser(description="Convert IRS transcripts to a formatted Excel workbook.")
    ap.add_argument("input", nargs="*",
                    help="transcript PDF(s) or .txt, or one folder of them. Include the tax return "
                         "transcript to get the Return Match. Omit to pick files in a dialog.")
    ap.add_argument("-o", "--out", help="output .xlsx path")
    ap.add_argument("--dump-labels", action="store_true",
                    help="list every label found and whether it mapped, then exit")
    ap.add_argument("--mapping-report", action="store_true",
                    help="always save the shareable exception report, even when nothing is unmapped")
    ap.add_argument("--self-test", action="store_true",
                    help="make a workbook from a made-up transcript, to check that the tool works here")
    ap.add_argument("--dump-text", action="store_true",
                    help="print the extracted text layer, then exit")
    args = ap.parse_args()

    missing = _missing_packages()
    if missing:
        print("Missing required package(s): " + ", ".join(missing), file=sys.stderr)
        print("Install them with:  python -m pip install " + " ".join(missing), file=sys.stderr)
        return 1

    if args.self_test:
        return _self_test()
    if resources.update_interrupted():
        print(resources.INTERRUPTED)
        return 1

    if not args.input:
        _ask_report_folder()
        picked = _pick_files()
        if not picked:
            print("No file chosen.")
            return 1
        args.input = [str(p) for p in picked]

    srcs = [Path(a).expanduser() for a in args.input]
    for s_ in srcs:
        if not s_.exists():
            print(f"Not found: {s_}", file=sys.stderr)
            return 1
    files: list[Path] = []
    for s_ in srcs:
        if s_.is_dir():
            files += sorted(p for p in s_.iterdir() if p.suffix.lower() in TRANSCRIPT_SUFFIXES)
        else:
            files.append(s_)
    if not files:
        print(f"No .pdf or .txt files in {', '.join(map(str, srcs))}", file=sys.stderr)
        return 1

    if args.dump_text:
        for f in files:
            lines, _ = extract_text(f)
            print(f"\n===== {f.name} =====")
            print("\n".join(lines))
        return 0

    groups = classify(files)
    for f, why in groups["skipped"]:
        print(f"  Skipped {f.name}: {why}")
    if not groups["wi"]:
        if groups["returns"]:
            print("Only a return transcript was found. The Return Match also needs the Wage and "
                  "Income transcript for the same year. Select both.", file=sys.stderr)
        else:
            print("No Wage and Income transcript found.", file=sys.stderr)
        return 1

    if args.dump_labels:
        merged = merge_wi([i["path"] for i in groups["wi"]])
        b = [r for r in merged["records"] if r["form"] in ("1099-B", "1099-DA")]
        print(f"Records: {len(merged['records'])} total, {len(b)} on Form 1099-B or 1099-DA")
        by_form: dict[str, int] = {}
        for r in merged["records"]:
            by_form[r["form"]] = by_form.get(r["form"], 0) + 1
        print("\nForms found:")
        for k, v in sorted(by_form.items()):
            print(f"  {k:12} {v} record(s)")
        print("\nMapped fields seen, by form:")
        seen: dict[str, int] = {}
        for r in merged["records"]:
            for k in r["values"]:
                seen[f"{r['form']} | {k}"] = seen.get(f"{r['form']} | {k}", 0) + 1
        for k, v in sorted(seen.items()):
            print(f"  {k:44} {v}")
        print("\nUnmapped labels (extend reference/field_map.yaml):")
        for label, count in merged["unmapped_labels"] or [("none", "")]:
            print(f"  {label}  x{count}")
        for w in merged["warnings"]:
            print(f"\nWARNING: {w}")
        return 0

    # One workbook per tax year. Adding two years together gives totals that mean nothing.
    years = sorted({i["year"] or "unknown year" for i in groups["wi"]})
    if len(years) > 1:
        print(f"  These transcripts cover {', '.join(years)}. Making one workbook for each.")
    for r in groups["returns"]:
        if len(years) > 1 and r["year"] not in years:
            print(f"  {r['path'].name} has no Wage and Income transcript for the same year, so it was not used.")
    for year in years:
        wi = [i for i in groups["wi"] if (i["year"] or "unknown year") == year]
        rets = groups["returns"] if len(years) == 1 else [r for r in groups["returns"] if r["year"] == year]
        out = _writable_target(_output_path(args.out, srcs, wi[0]["path"], year if len(years) > 1 else ""))
        _print_summary(process(wi, rets, out, always_report=args.mapping_report))
    return 0


def _output_path(chosen: str | None, srcs: list[Path], first: Path, year: str) -> Path:
    if chosen:
        out = Path(chosen).expanduser()
    elif len(srcs) == 1 and srcs[0].is_dir():
        out = srcs[0] / "transcript_summary.xlsx"
    else:
        out = first.with_suffix(".xlsx")
    return out.with_name(f"{out.stem} {year}{out.suffix}") if year else out


def _print_summary(res: dict) -> None:
    print(f"Wrote {res['out']}")
    if res["report"]:
        print(f"  Exception report, built to leave out client data: {res['report']}")
        if res["shared"] is False:
            print("  It could not be saved in the folder chosen for exception reports, so it is next to the workbook.")
        if res["not_recognized"] and (resources.install_root() / "support").is_dir():
            print("  The tool did not recognize something. To help fix that, double-click report_a_problem in its folder.")
    n_b = res["capital_transactions"]
    print(f"  Information returns parsed: {res['records']}")
    print(f"  1099-B and 1099-DA transactions: {n_b}")
    print(f"  Other information returns: {res['records'] - n_b}")
    print(f"  Records flagged for review: {res['flagged']}")
    rc = res["recon"]
    if rc and rc["compared"]:
        sm = rc["summary"]
        print(f"  Return Match: {sm['problems']} item(s) need a look "
              f"({sm['high']} high severity). See the Return Match sheet.")
        if sm["not_found"]:
            print(f"  *** Return Match: {sm['not_found']} item(s) could NOT be compared, because the "
                  "return transcript line was not found.")
    elif rc:
        print("  Return Match: no comparison made. See the Return Match sheet.")
    if res["stray_count"]:
        print()
        print(f"  *** WARNING: {res['stray_count']} dollar amount(s) totaling ${res['stray_total']:,.2f} "
              "could not be placed in a box.")
        print("  *** They are NOT in any total. See the Exceptions sheet.")
    print("  Open the file in Excel once. Excel computes the formula results; "
          "a preview pane may show formula cells as blank until then.")
    for w in res["warnings"]:
        print(f"  WARNING: {w}")
    if res["unmapped_labels"]:
        print(f"  {res['unmapped_labels']} unmapped labels, see Unmapped Fields sheet")
    if res["unknown_forms"]:
        print()
        print(f"  *** WARNING: form types with no field map: {', '.join(res['unknown_forms'])}")
        print("  *** Their amounts are NOT in any total. Work them from the PDF and report it.")


def _writable_target(out: Path) -> Path:
    """Fall back to the Desktop when the chosen folder cannot be written.

    Common on a shared server: a user opens a transcript from a read-only
    network folder, and the default output path sits beside it.
    """
    import os
    import tempfile
    for candidate in (out, Path.home() / "Desktop" / out.name, Path.home() / out.name,
                      Path(tempfile.gettempdir()) / out.name):
        try:
            candidate.parent.mkdir(parents=True, exist_ok=True)
            probe = candidate.parent / f".write_test_{os.getpid()}"
            probe.touch()
            probe.unlink()
            if candidate != out:
                print(f"  Cannot write to {out.parent}, saving to {candidate.parent} instead.")
            return candidate
        except OSError:
            continue
    return out


def _missing_packages() -> list[str]:
    import importlib.util
    wanted = {"pdfplumber": "pdfplumber", "openpyxl": "openpyxl", "yaml": "pyyaml"}
    return [pkg for mod, pkg in wanted.items() if importlib.util.find_spec(mod) is None]


def _clean_dropped_path(raw: str) -> str:
    """Terminals mangle dragged-in paths. macOS escapes spaces, Windows adds quotes."""
    t = raw.strip()
    if len(t) > 1 and t[0] == t[-1] and t[0] in "\"'":
        t = t[1:-1]
    return t.replace("\\ ", " ").strip()


def _self_test() -> int:
    import tempfile
    fixture = resources.resource_path("tests", "fixtures", "synthetic_wi_transcript.txt")
    with tempfile.TemporaryDirectory() as tmp:
        resources.REPORT_FOLDER_FILE = Path(tmp) / "none"
        res = process(classify([fixture])["wi"], [], Path(tmp) / "check.xlsx")
        ok = res["out"].exists() and res["records"] > 0 and not res["merged"]["dollar_audit"]["missing"]
    print("The tool works on this computer." if ok else "The check did not pass.")
    return 0 if ok else 1


def _ask_report_folder() -> None:
    """First run only: where should exception reports go? The easy answer is one click."""
    setting = resources.REPORT_FOLDER_FILE
    if resources.is_frozen() or setting.exists() or not _can_write(setting.parent):
        return                                  # already answered, or a shared copy set up by someone else
    default = resources.install_root() / "Exceptions"
    ask = ("When something on a transcript needs a look, this tool saves a small exception report. "
           "It is built to leave out client details such as names, ID numbers, and amounts.\n\n"
           "Save these reports in a folder named Exceptions, inside this tool's folder?")
    chosen = ""
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox
        root = tk.Tk()
        root.withdraw()
        # No parent= here: on a Mac, a question tied to a hidden window is hidden too, and the tool waits forever.
        if not messagebox.askyesno("Exception reports", ask + "\n\nYes is recommended. Choose No to pick another folder."):
            chosen = filedialog.askdirectory(title="Choose a folder for exception reports") or ""
        root.destroy()
    except Exception:
        print(ask)
        try:
            chosen = _clean_dropped_path(input("Press Enter for yes, or type another folder: "))
        except (EOFError, RuntimeError):        # nobody there to answer
            pass
    try:
        folder = Path(chosen).expanduser() if chosen else default
        usable = folder.is_absolute() and _can_write(folder, make=True)
    except (RuntimeError, ValueError):          # ~someone who does not exist, or not a path at all
        usable = False
    if not usable:
        print(f"  That folder cannot be used, so exception reports will go in {default}.")
        folder = default
        _can_write(folder, make=True)
    try:
        resources.set_report_folder("Exceptions" if folder == default else str(folder))
        print(f"Exception reports will be saved in {folder}.\n")
    except OSError:
        pass                                    # it asks again next time


def _can_write(folder: Path, make: bool = False) -> bool:
    import tempfile
    try:
        if make:
            folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=folder):
            return True
    except OSError:
        return False


def _pick_files():
    """Native file dialog when Tk is available, typed path otherwise. Several files allowed,
    so the W&I transcript and the return transcript can be chosen together."""
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        chosen = filedialog.askopenfilenames(
            title="Choose the IRS transcript(s). Add the return transcript for a Return Match.",
            filetypes=[("Transcript PDF or text", "*.pdf *.txt"), ("All files", "*.*")])
        root.destroy()
        return [Path(c) for c in chosen] if chosen else []
    except Exception:
        pass
    typed = _clean_dropped_path(
        input("Path to the transcript (or drag the file into this window, then press Enter): "))
    return [Path(typed)] if typed else []


if __name__ == "__main__":
    raise SystemExit(main())
