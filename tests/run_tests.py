"""
Regression test. Run from the tool folder before replacing the shared copy:

    python tests/run_tests.py

Checks the reference maps, then runs every fixture in tests/fixtures through the parser
and the workbook builder and compares key totals with tests/expected.json. Any difference
means the update changed results on a known transcript: find out why before deploying.

Then runs tests/accuracy_tests.py, whose expected figures were worked out by hand, including
the same transcripts as real PDFs.

Then checks the Return Match (tests/fixtures/returns), the UltraTax import sheets, and the
batch run. When LibreOffice is installed it also recalculates the Return Match workbook and
confirms Excel's formulas reach the same statuses as Python. Without LibreOffice that one
check is skipped, which is fine on the server.

After a deliberate change in results, refresh the baseline with --update and review the
diff of tests/expected.json.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import resources  # noqa: E402
from accuracy_tests import run_all as accuracy_tests  # noqa: E402
from check_maps import main as check_maps  # noqa: E402
from support_tests import run_all as support_tests  # noqa: E402
from transcript_excel import build  # noqa: E402
from transcript_parse import parse  # noqa: E402

resources.REPORT_FOLDER_FILE = ROOT / "tests" / "no-report-folder"   # test reports stay out of a real shared folder

EXPECTED = ROOT / "tests" / "expected.json"
FIX = ROOT / "tests" / "fixtures"
SYN_WI = FIX / "synthetic_wi_transcript.txt"
SYN_RET = FIX / "returns" / "synthetic_return_transcript.txt"


class Checks:
    def __init__(self):
        self.failures = 0

    def __call__(self, name: str, ok: bool, detail: str = "") -> None:
        print(f"  {'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f": {detail}"))
        self.failures += 0 if ok else 1


def status_table(check: Checks) -> None:
    from reconcile import status_for
    cases = [
        ("return_lower", 100.0, 100.0, "Match"), ("return_lower", 100.0, 95.0, "Match"),
        ("return_lower", 100.0, 80.0, "SHORT: IRS has more"),
        ("return_lower", 100.0, 150.0, "Return higher (usually fine)"),
        ("return_lower", 100.0, None, "Not found on return transcript"),
        ("return_lower", 0.0, None, "No activity"),
        ("return_higher", 100.0, 150.0, "OVER: return claims more"),
        ("return_higher", 100.0, 50.0, "Return lower (usually fine)"),
        ("either", 100.0, 150.0, "OVER: return claims more"),
        ("either", 100.0, 50.0, "SHORT: return claims less"),
        ("presence", 5000.0, 0.0, "MISSING: IRS shows sales, return shows none"),
        ("presence", 5000.0, -300.0, "Present"), ("presence", 0.0, None, "No activity"),
    ]
    bad = [(c, status_for(c[0], c[1], c[2], 10.0)) for c in cases
           if status_for(c[0], c[1], c[2], 10.0) != c[3]]
    check("Return Match status rules", not bad, f"{bad}")


def excel_agrees(check: Checks, xlsx: Path, recon: dict, tmp: Path) -> None:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        print("  skip Excel formula check (LibreOffice not installed)")
        return
    from openpyxl import load_workbook
    out = tmp / "recalc"
    out.mkdir(exist_ok=True)
    subprocess.run([soffice, "--headless", "--calc", "--convert-to", "xlsx", "--outdir", str(out),
                    str(xlsx)], capture_output=True, timeout=180)
    wb = load_workbook(out / xlsx.name, data_only=True)
    ws = wb["Return Match"]
    bad = []
    for i, r in enumerate(recon["rows"]):
        row = 9 + i
        irs, ret, st = ws.cell(row=row, column=3).value, ws.cell(row=row, column=5).value, \
            ws.cell(row=row, column=7).value
        ret = None if ret in ("", None) else ret
        if st != r["status"] or abs((irs or 0) - r["irs_value"]) > 0.005 or \
                (ret is None) != (r["ret_value"] is None) or \
                (ret is not None and abs(ret - r["ret_value"]) > 0.005):
            bad.append((r["id"], st, r["status"], irs, r["irs_value"], ret, r["ret_value"]))
    errors = [f"{s.title}!{c.coordinate}" for s in wb.worksheets for rw in s.iter_rows()
              for c in rw if isinstance(c.value, str) and c.value.startswith("#")
              and c.value.rstrip("!?/0").upper() in ("#REF", "#VALUE", "#NAME", "#DIV", "#N/A", "#NUM")]
    check(f"Excel formulas agree with Python ({len(recon['rows'])} checks)", not bad, f"{bad[:3]}")
    check("no formula errors after recalculation", not errors, f"{errors[:5]}")


def return_match_tests(check: Checks, tmp: Path, actual: dict, expected: dict) -> None:
    from pipeline import classify, process
    from reconcile import reconcile
    from return_parse import parse_return
    from pipeline import merge_wi

    status_table(check)
    g = classify([SYN_WI, SYN_RET])
    check("sorts W&I and return transcripts", len(g["wi"]) == 1 and len(g["returns"]) == 1,
          f"{len(g['wi'])} W&I, {len(g['returns'])} return")
    res = process(g["wi"], g["returns"], tmp / "return_match.xlsx", report_dir=tmp)
    rc = res["recon"]
    got = {"statuses": {r["id"]: r["status"] for r in rc["rows"]},
           "problems": rc["summary"]["problems"], "high": rc["summary"]["high"],
           "short_total_high": rc["summary"]["short_total_high"], "warnings": len(rc["warnings"])}
    key = "return_match: synthetic pair"
    actual[key] = got
    want = expected.get(key)
    if want is None:
        print(f"  NEW  {key}: no baseline yet")
    else:
        diffs = {k: (want.get(k), got.get(k)) for k in set(want) | set(got) if want.get(k) != got.get(k)}
        check(key, not diffs, f"{diffs}")
    excel_agrees(check, tmp / "return_match.xlsx", rc, tmp)

    wi = merge_wi([SYN_WI])
    text = SYN_RET.read_text(encoding="utf-8")
    wrong = tmp / "wrong_year_return.txt"
    wrong.write_text(text.replace("Dec. 31, 2024", "Dec. 31, 2023"), encoding="utf-8")
    r = reconcile(wi, parse_return(wrong))
    check("different tax years are not compared", not r["compared"]
          and any("Tax years differ" in w for w in r["warnings"]), f"{r['warnings']}")
    joint = tmp / "joint_return.txt"
    joint.write_text(text.replace("FILING STATUS: Single", "FILING STATUS: Married Filing Joint")
                     .replace("SPOUSE SSN:\n", "SPOUSE SSN: XXX-XX-9999\n"), encoding="utf-8")
    r = reconcile(wi, parse_return(joint))
    check("joint return without spouse W&I warns", any("spouse" in w for w in r["warnings"]),
          f"{r['warnings']}")
    other = tmp / "other_taxpayer_return.txt"
    other.write_text(text.replace("XXX-XX-0000", "XXX-XX-5555"), encoding="utf-8")
    r = reconcile(wi, parse_return(other))
    check("different taxpayer warns", any("different taxpayers" in w for w in r["warnings"]),
          f"{r['warnings']}")


def ultratax_tests(check: Checks, tmp: Path) -> None:
    from openpyxl import load_workbook
    from pipeline import classify, process
    from resources import settings
    if not settings().get("ultratax_import_sheets"):
        print("  skip UltraTax sheets (turned off in reference/settings.yaml)")
        return
    for fx in ("synthetic_wi_transcript.txt", "digital_asset_wi_transcript.txt"):
        g = classify([FIX / fx])
        out = tmp / f"ut_{fx}.xlsx"
        res = process(g["wi"], [], out, report_dir=tmp)
        wb = load_workbook(out)
        ut = [ws for ws in wb.worksheets if ws.title.startswith("UT")]
        total = round(sum(ws.cell(row=r, column=5).value or 0 for ws in ut
                          for r in range(2, ws.max_row + 1)), 2)
        check(f"UltraTax sheets carry every sale ({fx})", total == res["capital_proceeds"],
              f"UT sheets {total} vs 8949 detail {res['capital_proceeds']}")


def batch_tests(check: Checks, tmp: Path) -> None:
    from batch_run import run
    inbox, outbox = tmp / "INBOX", tmp / "OUTBOX"
    (inbox / "Client A").mkdir(parents=True)
    (inbox / "Client B").mkdir()
    (inbox / "_archive").mkdir()
    shutil.copy(SYN_WI, inbox / "Client A" / "wi.txt")
    shutil.copy(SYN_RET, inbox / "Client A" / "return.txt")
    (inbox / "Client B" / "scan.pdf").write_bytes(b"%PDF-1.4 not really a pdf")
    shutil.copy(SYN_WI, inbox / "loose.txt")
    s1 = run(inbox, outbox, quiet=True)
    a = next((r for r in s1["rows"] if r["client"] == "Client A"), {})
    b = next((r for r in s1["rows"] if r["client"] == "Client B"), {})
    check("batch: processes a client folder with its return transcript",
          s1["processed"] == 1 and a.get("rm_problems") == 8 and
          (outbox / "Client A" / "Client A 2024 transcript.xlsx").exists(), f"{a}")
    check("batch: unreadable file is reported, not fatal",
          b.get("status") == "Needs attention" and "scan.pdf" in b.get("attention", ""), f"{b}")
    check("batch: loose inbox file is skipped and reported", s1["loose_files"] == ["loose.txt"])
    check("batch: roll-up written", (outbox / "Roll-up.xlsx").exists())
    s2 = run(inbox, outbox, quiet=True)
    check("batch: second run skips unchanged clients", s2["processed"] == 0
          and s2["skipped_current"] == 1, f"{s2['processed']} processed")
    time.sleep(1.1)
    os.utime(inbox / "Client A" / "wi.txt")
    s3 = run(inbox, outbox, quiet=True)
    check("batch: changed client is reprocessed", s3["processed"] == 1)
    (outbox / ".batch.lock").write_text("x", encoding="utf-8")
    try:
        run(inbox, outbox, quiet=True)
        check("batch: refuses to run while another run holds the lock", False, "it ran")
    except SystemExit:
        check("batch: refuses to run while another run holds the lock", True)
    finally:
        (outbox / ".batch.lock").unlink()


def summarize(p: dict) -> dict:
    recs = p["records"]
    cap = [r for r in recs if r["form"] in ("1099-B", "1099-DA")]
    return {
        "records": len(recs),
        "forms": sorted({r["form"] for r in recs}),
        "capital_transactions": len(cap),
        "capital_proceeds": round(sum(r.get("proceeds") or 0 for r in cap), 2),
        "federal_withholding": round(sum(r["values"].get("fed_withheld") or 0 for r in recs), 2),
        "dollar_amounts_captured": sum(1 for r in recs for v in r["values"].values() if isinstance(v, float)),
        "dollar_total_captured": round(sum(v for r in recs for v in r["values"].values()
                                           if isinstance(v, float)), 2),
        "unmapped_labels": len(p["unmapped_labels"]),
        "approximate_matches": len(p["approx_matches"]),
        "unknown_forms": [d for d, _ in p["unknown_forms"]],
        "stray_dollar_amounts": sum(len(r.get("unmapped_money", [])) for r in recs),
        "records_flagged": sum(1 for r in recs if r["flags"]),
    }


def main() -> int:
    update = "--update" in sys.argv
    print("Checking reference maps...")
    if check_maps() != 0:
        return 1
    expected = json.loads(EXPECTED.read_text(encoding="utf-8")) if EXPECTED.exists() else {}
    actual, failures = {}, 0
    with tempfile.TemporaryDirectory() as tmp:
        for fx in sorted((ROOT / "tests" / "fixtures").glob("*.txt")):
            try:
                p = parse(fx)
                build(p, Path(tmp) / f"{fx.stem}.xlsx")
            except Exception as e:  # a crash is the worst regression
                print(f"  FAIL {fx.name}: crashed with {type(e).__name__}: {e}")
                failures += 1
                continue
            actual[fx.name] = s = summarize(p)
            want = expected.get(fx.name)
            if want is None:
                print(f"  NEW  {fx.name}: no baseline yet")
            elif want != s:
                failures += 1
                print(f"  FAIL {fx.name}")
                for k in sorted(set(want) | set(s)):
                    if want.get(k) != s.get(k):
                        print(f"         {k}: expected {want.get(k)!r}, got {s.get(k)!r}")
            else:
                print(f"  ok   {fx.name}")
        check = Checks()
        print("Accuracy, against figures worked out by hand...")
        accuracy_tests(check, Path(tmp), lambda xlsx, recon: excel_agrees(check, xlsx, recon, Path(tmp)))
        print("Return Match...")
        return_match_tests(check, Path(tmp), actual, expected)
        print("UltraTax import sheets...")
        ultratax_tests(check, Path(tmp))
        print("Batch run...")
        batch_tests(check, Path(tmp))
        print("First run, updates and problem reports...")
        support_tests(check, Path(tmp))
        failures += check.failures
    if update:
        EXPECTED.write_text(json.dumps(actual, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"Baseline written for {len(actual)} fixture(s).")
        return 0
    print("ALL PASSED" if not failures else f"{failures} FAILURE(S). Do not deploy until explained.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
