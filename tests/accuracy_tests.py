"""
Accuracy tests. Every expected figure here was worked out by hand from the made-up
transcript text in the test, never copied from the tool's output. run_tests.py --update
does not touch them: if one fails, the tool is wrong or the rule changed on purpose.

All data is fabricated.
"""
from __future__ import annotations


import ast
import os
import re
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

FIX = Path(__file__).resolve().parent / "fixtures"
SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
HEAD = "Wage and Income Transcript\nRequest Date: 02-01-2026\nTax Period Requested: 12-31-2025\n"
W2 = "Form W-2 Wage and Tax Statement\nEmployer Identification Number (EIN): 000000001\nTEST CO\n"
INT = "Form 1099-INT\nPayer:\nPayer's Federal Identification Number (FIN): 000000002\nTEST BANK\n"


def make_pdf(pages: list[list[str]], path: Path) -> Path:
    """Write a plain text PDF, one inner list of lines per page. An empty list is a page with
    no text on it, like a scanned page. Standard library only."""
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>"]
    kids = []
    for lines in pages:
        text = b"BT /F1 8 Tf 12 TL 36 760 Td\n"
        for ln in lines:
            s = ln.encode("cp1252", "replace")
            s = s.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
            text += b"(" + s + b") Tj T*\n"
        text += b"ET"
        objs.append(b"<< /Length %d >>\nstream\n" % len(text) + text + b"\nendstream")
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 792 792] /Resources "
                    b"<< /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % len(objs))
        kids.append(b"%d 0 R" % len(objs))
    objs[1] = b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d >>" % len(kids)
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, start)
    path.write_bytes(out)
    return path


def amount_tests(check, tmp: Path) -> None:
    from transcript_parse import is_long_term, parse, to_money

    reads = {"$1,234.56": 1234.56, "1234.56": 1234.56, "$0.00": 0.0, "$50": 50.0, "-$5.00": -5.0,
             "$-5.00": -5.0, "($1,234.56)": -1234.56, "$ 1,000,000.00": 1000000.0}
    bad = {k: to_money(k) for k, v in reads.items() if to_money(k) != v}
    check("reads well-formed amounts", not bad, f"{bad}")
    refuses = ["$33,07", "$1.234,56", "$5,232,51", "$0,123.45", "4$,250.17", "$1,23.00", "$1.234",
               "($5.00", "$5.00)", "(-$5.00)", "$5.00-", "$", "", None]
    bad = {k: to_money(k) for k in refuses if to_money(k) is not None}
    check("refuses misread amounts instead of guessing", not bad, f"{bad}")
    check("per-share prices may have more than two decimals",
          to_money("$12.3456", per_share=True) == 12.3456 and to_money("$12.3456") is None)

    # Bought, sold, long-term? Held more than one year, counting from the day after purchase.
    cases = [((2024, 2, 1), (2025, 2, 1), False), ((2024, 2, 1), (2025, 2, 2), True),
             ((2023, 3, 1), (2024, 3, 1), False), ((2023, 3, 1), (2024, 3, 2), True),
             ((2022, 6, 15), (2023, 6, 15), False), ((2022, 6, 15), (2023, 6, 16), True),
             ((2023, 2, 28), (2024, 2, 29), False), ((2023, 2, 28), (2024, 3, 1), True),
             ((2024, 2, 29), (2025, 2, 28), False), ((2024, 2, 29), (2025, 3, 1), True)]
    bad = [c for c in cases if is_long_term(date(*c[0]), date(*c[1])) != c[2]]
    check("holding period: one year to the day is short-term", not bad, f"{bad}")

    def one(body: str) -> tuple[dict, dict]:
        f = tmp / "one.txt"
        f.write_text(HEAD + body, encoding="utf-8")
        p = parse(f)
        return p["records"][0], p

    r, p = one(W2 + "Federal Income Tax Withheld: $1,234.00\nTax Withheld: $5,000.00\n")
    check("a second amount for the same box is set aside and flagged",
          r["values"].get("fed_withheld") == 1234.0 and [a for _, a in r["unmapped_money"]] == [5000.0]
          and any("Two amounts" in f and "$5,000.00" in f for f in r["flags"]), f"{r['flags']}")
    r, p = one(INT + "Interest: $0.00\nInterest: $900.00\n")
    check("a real amount after a zero for the same box is not lost",
          [a for _, a in r["unmapped_money"]] == [900.0], f"{r['unmapped_money']}")
    r, p = one(INT + "Interest: $900.00\nInterest: $900.00\n")
    check("the same amount printed twice is counted once and flagged",
          r["values"].get("interest") == 900.0 and not r["unmapped_money"]
          and any("printed twice" in f for f in r["flags"]) and not p["warnings"], f"{r['flags']}")

    for name, gap in (("a blank line", "\n"),
                      ("a page break", "\nThis Product Contains Sensitive Taxpayer Data\nPage 2 of 3\n\n")):
        r, p = one(W2 + "Wages, Tips and Other Compensation:\n" + gap + "$50,000.00\n"
                   "Federal Income Tax Withheld: $4,000.00\n")
        check(f"an amount after {name} is kept and flagged",
              r["values"].get("wages") == 50000.0 and r["values"].get("fed_withheld") == 4000.0
              and any("apart from its label" in f for f in r["flags"]) and not p["warnings"],
              f"{r['values']} {p['warnings']}")
    r, p = one(W2 + "Wages, Tips and Other Compensation:\n\n2025\nFederal Income Tax Withheld: $4,000.00\n")
    check("a plain number after a blank line is not taken for an amount", "wages" not in r["values"],
          f"{r['values']}")

    for name, body in (("on the label line", "Wages, Tips and Other Compensation: $33,07\n"),
                       ("on the next line", "Wages, Tips and Other Compensation:\n$33,07\n"),
                       ("with the dollar sign misread", "Wages, Tips and Other Compensation:\nS1,234.56\n")):
        r, p = one(W2 + body)
        check(f"an unreadable amount {name} is reported", "wages" not in r["values"]
              and any("Could not read the amount" in f for f in r["flags"])
              and any("could not be read" in w for w in p["warnings"]), f"{r['flags']} {p['warnings']}")

    # Six dollar amounts, one of them zero: two boxes, one unknown label, one loose amount, one
    # on a line the parser cannot place at all.
    r, p = one(W2 + "Wages, Tips and Other Compensation: $50,000.00\nFederal Income Tax Withheld: $4,000.00\n"
               "Social Security Tips: $0.00\nBrand New Box: $77.00\n$88.00\nSee note, $99.00 was adjusted\n")
    a = p["dollar_audit"]
    check("every printed dollar amount is accounted for",
          (a["printed"], a["placed"], a["set_aside"], len(a["missing"])) == (5, 2, 2, 1)
          and "$99.00" in a["missing"][0] and any("did not land" in w for w in p["warnings"]), f"{a}")


def duplicate_tests(check, tmp: Path) -> None:
    from pipeline import merge_wi

    d = tmp / "dup"
    d.mkdir()
    bank = INT + "Interest: $100.00\n"
    head = HEAD + "TIN Provided: XXX-XX-1234\n"
    (d / "a.txt").write_text(head + bank, encoding="utf-8")
    (d / "a (1).txt").write_text(head + bank, encoding="utf-8")
    (d / "later.txt").write_text(head.replace("02-01-2026", "04-01-2026") + bank, encoding="utf-8")
    (d / "more.txt").write_text(head + bank + W2 + "Wages, Tips and Other Compensation: $10.00\n", encoding="utf-8")
    (d / "spouse.txt").write_text(head.replace("1234", "9876") + bank, encoding="utf-8")

    def total(*names):
        m = merge_wi([d / n for n in names])
        return round(sum(r["values"].get("interest", 0.0) for r in m["records"]), 2), m["warnings"]

    t, w = total("a.txt", "a (1).txt")
    check("the same file twice is counted once, with a warning", t == 100.0
          and any("counted once" in x for x in w), f"{t} {w}")
    t, w = total("a.txt", "later.txt")
    check("the same transcript requested twice is counted once", t == 100.0
          and any("counted once" in x for x in w), f"{t} {w}")
    t, w = total("a.txt", "more.txt")
    check("a partly overlapping transcript is kept but warned about", t == 200.0
          and any("share 1 identical" in x for x in w), f"{t} {w}")
    t, w = total("a.txt", "spouse.txt")
    check("a spouse's matching form is never removed", t == 200.0
          and not any("counted once" in x for x in w), f"{t} {w}")


def pdf_tests(check, tmp: Path) -> None:
    """The tool is used on PDFs, so prove it on PDFs, not only on text files."""
    from transcript_parse import parse

    for fx in sorted(FIX.glob("*.txt")):
        lines = fx.read_text(errors="replace", encoding="utf-8").splitlines()
        pages = [lines[i:i + 58] for i in range(0, len(lines), 58)]
        a, b = parse(fx), parse(make_pdf(pages, tmp / f"{fx.stem}.pdf"))

        def money(p):
            return [(r["form"], sorted(v for v in r["values"].values() if isinstance(v, float)),
                     sorted(x for _, x in r["unmapped_money"])) for r in p["records"]]
        check(f"PDF gives the same amounts as text ({fx.stem})",
              money(a) == money(b) and a["dollar_audit"] == b["dollar_audit"], "amounts differ")

    # One W-2 that runs across a page break in the middle of a label and its amount.
    p = parse(make_pdf([(HEAD + W2 + "Wages, Tips and Other Compensation:").splitlines(),
                        ["This Product Contains Sensitive Taxpayer Data", "$50,000.00",
                         "Federal Income Tax Withheld: $4,000.00"]], tmp / "two_page.pdf"))
    v = p["records"][0]["values"]
    check("PDF: a form split across two pages is read whole", len(p["records"]) == 1
          and v.get("wages") == 50000.0 and v.get("fed_withheld") == 4000.0, f"{v}")
    p = parse(make_pdf([(HEAD + W2 + "Wages, Tips and Other Compensation: $50,000.00").splitlines(), []],
                       tmp / "scanned_page.pdf"))
    check("PDF: a page with no readable text is reported", bool(p["warnings"]), f"{p['warnings']}")


def encoding_tests(check, tmp: Path) -> None:
    """Windows PCs do not default to UTF-8, so nothing may lean on the computer's default."""
    from transcript_parse import parse

    scripts = Path(__file__).resolve().parent.parent / "scripts"
    bare = []
    for f in sorted(scripts.glob("*.py")):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            name = getattr(getattr(n, "func", None), "attr", getattr(getattr(n, "func", None), "id", ""))
            if name in ("read_text", "write_text") and not any(k.arg == "encoding" for k in n.keywords):
                bare.append(f"{f.name}:{n.lineno}")
    check("encoding: every text file the tool reads or writes names its encoding", not bare, f"{bare}")

    # The same transcript saved as text by different programs.
    body = (HEAD + "Form 1099-B\nPayer:\nTEST BROKER\nDescription: TEST CO \u2013 CLASS A\nProceeds: $500.00\n"
            "Date Acquired: 01-02-2020\nDate Sold or Disposed: 03-04-2025\nType of Gain or Loss: Short\u2013term\n")
    for how in ("utf-8", "utf-8-sig", "cp1252"):
        f = tmp / f"saved_{how}.txt"
        f.write_bytes(body.encode(how))
        p = parse(f)
        r = p["records"][0]
        check(f"encoding: a text transcript saved as {how} reads the same",
              (r["term"], r["values"].get("description"))
              == ("ST", "TEST CO \u2013 CLASS A"),
              f"{r['term']} {r['values'].get('description')}")

    # A client folder name the screen or log cannot show must not stop the run.
    inbox, outbox = tmp / "IN5", tmp / "OUT5"
    client = "\u0141ukasz Test"
    (inbox / client).mkdir(parents=True)
    (inbox / client / "wi.txt").write_text(HEAD + INT + "Interest: $5.00\n", encoding="utf-8")
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, str(scripts / "batch_run.py"), "--inbox", str(inbox), "--outbox", str(outbox)],
                       capture_output=True, env=env)
    check("encoding: the batch finishes when a client name cannot be shown on screen",
          r.returncode == 0 and (outbox / "Roll-up.xlsx").exists()
          and (outbox / client / f"{client} 2025 transcript.xlsx").exists(), r.stderr.decode("cp1252")[-200:])
    r = subprocess.run([sys.executable, str(scripts / "run_transcript.py"), str(inbox / client / "wi.txt"),
                        "-o", str(tmp / f"{client}.xlsx")], capture_output=True, env=env)
    check("encoding: a single run finishes when the file name cannot be shown on screen",
          r.returncode == 0 and (tmp / f"{client}.xlsx").exists(), r.stderr.decode("cp1252")[-200:])


def social_security_tests(check, tmp: Path, agrees) -> None:
    """The current transcript prints total benefits paid. The return uses net benefits."""
    from pipeline import classify, process
    from transcript_parse import parse

    f = tmp / "ssa.txt"
    head = HEAD.replace("2025", "2024") + "SSN Provided: XXX-XX-0000\n"
    paid = "Pensions and Annuities (Total Benefits Paid): $12,000.00\n"
    rest = "Tax Withheld: $1,200.00\nTrust Fund Indicator: Retirement\nSSA/RRB Payments: Either RRB or SSA payments\n"

    def one(form: str, body: str) -> tuple[dict, dict]:
        f.write_text(head + f"Form {form}\nPayer:\nPayer's Federal Identification Number (FIN): 000000008\n"
                     f"TEST AGENCY\nBenefits\n{body}", encoding="utf-8")
        p = parse(f)
        return p["records"][0], p

    for form, net in (("SSA-1099", "net_benefits"), ("SSA-1099/RRB-1099", "net_benefits"), ("RRB-1099", "net_sseb")):
        r, p = one(form, paid + rest)
        check(f"{form}: total benefits paid counts as the benefit, with a note to confirm it",
              (r["values"].get("benefits_paid"), r["values"].get(net), r["values"].get("fed_withheld"))
              == (12000.0, 12000.0, 1200.0) and len(r["flags"]) == 1 and "box 5" in r["flags"][0]
              and not p["unmapped_labels"], f"{r['values']} {r['flags']} {p['unmapped_labels']}")
    for name, body, want, flags in (
            ("repaid benefits are subtracted", paid + "Benefits Repaid to SSA: $2,000.00\n", 10000.0, 0),
            ("no repayments needs no note", paid + "Benefits Repaid to SSA: $0.00\n", 12000.0, 0),
            ("more repaid than paid is negative", paid + "Benefits Repaid to SSA: $13,000.00\n", -1000.0, 0),
            ("a printed net amount is used as is", paid + "Net Benefits for the Year: $11,500.00\n", 11500.0, 1),
            ("a printed net of zero is used as is", paid + "Net Benefits for the Year: $0.00\n", 0.0, 1),
            ("a printed net that agrees needs no note",
             paid + "Benefits Repaid to SSA: $2,000.00\nNet Benefits for the Year: $10,000.00\n", 10000.0, 0),
            ("a repayment printed as a negative is subtracted", paid + "Benefits Repaid to SSA: -$2,000.00\n", 10000.0, 0),
            ("a repayment in parentheses is subtracted", paid + "Benefits Repaid to SSA: ($2,000.00)\n", 10000.0, 0),
            ("an amount on the payments line is flagged", "SSA/RRB Payments: $12,000.00\n", None, 1),
            ("an amount on the trust fund line is flagged", "Trust Fund Indicator: $12,000.00\n", None, 1),
            ("an unreadable net amount is not replaced", paid + "Net Benefits for the Year: $11,50\n", None, 1),
            ("an unreadable repayment is noted", paid + "Benefits Repaid to SSA: $2,00\n", 12000.0, 2),
            ("an unknown repayment label is noted", paid + "Repayments: $2,000.00\n", 12000.0, 2)):
        r, p = one("SSA-1099", body)
        got = r["values"].get("net_benefits")
        check(f"SSA-1099: {name}", got == want and len(r["flags"]) == flags,
              f"{got} {r['flags']} {p['warnings']}")

    f.write_text(head + "Form SSA-1099\nPayer:\nTEST AGENCY\n" + paid + INT + "note 12,000.00$ interest\n", encoding="utf-8")
    check("SSA-1099: the calculated net does not hide a lost amount of the same size",
          len(parse(f)["dollar_audit"]["missing"]) == 1, f"{parse(f)['dollar_audit']}")

    # Return Match: 12,000 on the transcript against nothing, then 12,000, on the return.
    text = (FIX / "returns" / "synthetic_return_transcript.txt").read_text(encoding="utf-8")
    line = next(ln for ln in text.splitlines() if ln.startswith("TOTAL SOCIAL SECURITY BENEFITS"))
    one("SSA-1099", paid + rest)
    for name, amount, shortfall in (("missing", "$0.00", True), ("reported", "$12,000.00", False)):
        ret, out = tmp / f"ssa_{name}_return.txt", tmp / f"ssa_{name}.xlsx"
        ret.write_text(text.replace(line, f"TOTAL SOCIAL SECURITY BENEFITS: {amount}"), encoding="utf-8")
        res = process(classify([f])["wi"], classify([ret])["returns"], out)
        agrees(out, res["recon"])
        row = next(x for x in res["recon"]["rows"] if x["id"] == "social_security")
        check(f"Return Match: benefits {name} on the return", row["irs_value"] == 12000.0
              and (row["status"] != "Match") == shortfall, f"{row}")


def header_tests(check, tmp: Path) -> None:
    """Labels from real mapping reports, and the ways a transcript can print its tax year."""
    from pipeline import classify, process
    from transcript_parse import parse

    f = tmp / "header.txt"
    f.write_text(HEAD + "Form 1099-R\nPayer:\nPayer's Federal Identification Number (FIN): 000000003\nTEST PLAN\n"
                 "Gross Distribution: $900.00\nFATCA Filing Requirement: No Requirement\n"
                 "IRA/SEP/SIMP Indicator: Checked\n", encoding="utf-8")
    p = parse(f)
    v = p["records"][0]["values"]
    check("1099-R: the IRA/SEP/SIMP and FATCA lines are recognized",
          (v.get("ira_sep_simple"), v.get("fatca")) == ("Checked", "No Requirement") and not p["unmapped_labels"],
          f"{v} {p['unmapped_labels']}")

    k1 = ("Schedule K-1 (Form 1065)\nPartnership:\nTEST LP\nBeginning Tax Period: 01-01-2019\n"
          "Ending Tax Period: 12-31-2019\nInterest: $5.00\n")
    bank = INT + "Interest: $5.00\n"
    for line, body, want in (
            ("Tax Period Requested: 12-31-2025", bank, "2025"),
            ("Tax Period Requested: December, 2025", bank, "2025"),
            ("Tax Period: December, 2025", bank, "2025"),
            ("Tax Period Requested 12-31-2025", bank, "2025"),
            ("Tax Period Ending: Dec. 31, 2025", bank, "2025"),
            ("Tax Period Requested:\nDecember, 2025", bank, "2025"),
            ("Tax Period Requested:\n\n12-31-2025", bank, "2025"),
            ("Tax Year: 2025", bank, "2025"),
            ("Request Date: 02-01-2026 Tax Period Requested: 12-31-2025", bank, "2025"),
            ("Tax Period Requested: 12-31-2025 Request Date: 02-01-2026", bank, "2025"),
            ("Tax Period Requested:....12-31-2025", bank, "2025"),
            ("Tax Period Requested: 12/2025", bank, "2025"),
            ("Tax Period Requested: 202512", bank, "2025"),
            ("Tax Period Requested: Dec 31 2025", bank, "2025"),
            ("Tax Period Requested: December,2025", bank, "2025"),
            ("Tax Period Requested: (12-31-2025)", bank, "2025"),
            ("Tax Period Requested: 12/2025\nFor tax years before 2022, call us.", bank, "2025"),
            ("For tax years before 2022, call us.", bank, None),
            ("Tax Period Requested: Request Date: 02-01-2026", bank, None),
            ("Tax Period Requested:\n02-01-2026", bank, None),
            ("Request Date: 02-01-2026", bank, None),
            ("Tax Period Requested:\nRequest Date: 02-01-2026", bank, None),
            ("Tax Period Requested:\n02-01-2026 12-31-2025", bank, None),
            ("Request Date: 02-01-2026", k1, None)):
        f.write_text(f"Wage and Income Transcript\n{line}\n{body}", encoding="utf-8")
        found = classify([f])["wi"][0]["year"]
        res = process(classify([f])["wi"], [], tmp / "header.xlsx", always_report=True)
        said = next(ln for ln in res["report"].read_text(encoding="utf-8").splitlines() if ln.startswith("Tax year:"))
        check(f"tax year from {line!r}{' above a K-1' if body == k1 else ''}",
              found == want and said.split(":")[1].strip() == (want or "not stated"), f"{found} | {said}")


def amount_in_words_tests(check, tmp: Path) -> None:
    """A dollar amount under a label that should hold words is kept and reported, unless it is zero."""
    from pipeline import classify, process

    f = tmp / "words.txt"
    ssa = HEAD + "Form SSA-1099\nPayer:\nTEST AGENCY\n"
    w2 = HEAD + "Form W-2\nEmployer:\nTEST CO\nWages, Tips and Other Compensation: $100.00\n"
    for name, text, want in (
            ("on the same line", ssa + "SSA/RRB Payments: $12,000.00\n", [12000.0]),
            ("on the next line", ssa + "SSA/RRB Payments:\n$12,000.00\n", [12000.0]),
            ("of zero", w2 + "Box 14 Other: $0.00\n", []),
            ("of zero on the next line", w2 + "Box 14 Other:\n$0.00\n", [])):
        f.write_text(text, encoding="utf-8")
        res = process(classify([f])["wi"], [], tmp / "words.xlsx")
        got = [a for r in res["merged"]["records"] for _, a in r["unmapped_money"]]
        check(f"an amount where words belong, {name}",
              got == want and res["not_recognized"] == bool(want) and not res["merged"]["dollar_audit"]["missing"],
              f"{got} {res['report']} {res['merged']['dollar_audit']}")


def note_tests(check, tmp: Path) -> None:
    """Every exception gets a report, and the report never repeats what the transcript says."""
    from mapping_report import _safe_label
    from pipeline import classify, process

    bad = []
    for name in ("transcript_parse.py", "pipeline.py"):
        for node in ast.walk(ast.parse((SCRIPTS / name).read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "append"
                    and isinstance(node.func.value, ast.Subscript)
                    and getattr(node.func.value.slice, "value", "") == "flags"):
                arg = node.args[0]
                if not (isinstance(arg, ast.Call) and getattr(arg.func, "id", "") == "note"
                        and isinstance(arg.args[0], ast.Constant)):
                    bad.append(f"{name}:{node.lineno}")
    check("notes: every review note is fixed wording with blanks", not bad, f"{bad}")

    def report(name: str, body: str) -> tuple[dict, str]:
        f = tmp / f"{name}.txt"
        f.write_text(HEAD + body, encoding="utf-8")
        res = process(classify([f])["wi"], [], tmp / f"{name}.xlsx")
        return res, res["report"].read_text(encoding="utf-8") if res["report"] else ""

    res, text = report("notes", "Form SSA-1099\nPayer:\nTEST AGENCY\nPensions and Annuities (Total Benefits Paid): $12,000.00\n")
    check("notes: a flagged item the tool read fine still gets a report",
          "SSA-1099 | The transcript shows total benefits paid ($...) and no repaid benefits" in text
          and "12,000" not in text and not res["not_recognized"], text)
    res, text = report("no colon", "Form SSA-1099\nPayer:\nTEST AGENCY\nTotal Benefits Paid $24,680.00\n")
    check("notes: an amount the tool missed altogether gets a report",
          res["not_recognized"] and "printed but not read: 1" in text and "24,680" not in text, text)

    # Made-up client details in every place a label, value or form name can carry them.
    for n, (body, never) in enumerate((
            (W2 + "Wages, Tips and Other Compensation: 5,28\n", "5,28"),
            (INT + "Interest: 1099 1120\n", "1099 1120"),
            (W2 + "MAY SALES CAPITAL: $5.00\n", "SALES"),
            (W2 + "Robert Zeltner: $5.00\n", "Zeltner|Robert"),
            (W2 + "Robert Zeltner: $5,0\n", "Zeltner|Robert|5,0"),
            (W2 + "Loan $1,234.56 to Bob Zeltner: $5.00\n", "Zeltner|Bob|1,234"),
            (W2 + "Balance 1,234.56 as of 12-31-2024: $5.00\n", "1,234|12-31|2024"),
            (W2 + "Ssn " + "-".join(("900", "12", "3456")) + ": $5.00\n", "900-|3456"), (W2 + "Ein 98-7654: $5.00\n", "98-|7654"),
            (W2 + "Call 907-555-0123: $5.00\n", "907|555|0123"), (W2 + "Acct 1234-5678 Zeltner: $5.00\n", "1234|5678|Zeltner"),
            (W2 + "P.O. Box 45, Sitka AK: $5.00\n", "45|Sitka"), (W2 + "PO Box 45: $5.00\n", "45"), (W2 + "P.O. Boxes 45: $5.00\n", "45"),
            (W2 + "P. O. Box 45: $5.00\n", "45"), (W2 + "Post Office Box 45: $5.00\n", "45"),
            ("Form 9977-ZELTNER\nAmount: $5.00\n", "ZELTNER|9977"),
            ("Form 1099-R\nPayer:\nTEST CO\nGross Distribution: $5.00\nDistribution Code(s): 1\nDistribution Code(s): May Sales\n",
             "May|Sales"),
            ("Form 1099-B\nPayer:\nTEST CO\nProceeds: $5.00\nType of Gain or Loss Code: May Sales Wash\n", "May|Sales W"),
            ("Form 1099-B\nPayer:\nTEST CO\nProceeds: $5.00\nType of Gain or Loss: Short-term\nmay marks 1040 allocated ct\n",
             "may marks|1040"))):
        res, text = report(f"leak {n}", body)
        check(f"notes: the report leaves out {never!r}", bool(text) and not re.search(never, text), text)
    for label in ("Pensions and Annuities (Total Benefits Paid)", "Box 12a Code D", "Section 409A Income", "Qualified Overtime Compensation"):
        check(f"notes: ordinary wording is kept whole: {label}", _safe_label(label) == label, f"{_safe_label(label)}")


def shared_report_tests(check, tmp: Path) -> None:
    """Each exception report goes to the one folder chosen for them, and never gets in the way."""
    import resources
    from batch_run import run
    from pipeline import classify, process

    f, setting, shared = tmp / "odd.txt", tmp / "report-folder.txt", tmp / "Shared reports"
    f.write_text(HEAD + INT + "Interest: $5.00\nBrand New Box: $6.00\n", encoding="utf-8")
    shared.mkdir()
    before, resources.REPORT_FOLDER_FILE = resources.REPORT_FOLDER_FILE, setting

    def go() -> dict:
        return process(classify([f])["wi"], [], tmp / "odd.xlsx")

    try:
        res = [go(), go()]
        beside = len(list(tmp.glob("exception-report-*")))
        check("shared reports: two reports in the same second do not replace each other",
              res[0]["report"] != res[1]["report"] and res[0]["report"].exists() and res[1]["report"].exists())
        res = res[0]
        check("shared reports: off until a folder is set", res["report"].exists() and res["shared"] is None)
        setting.write_text(f'# The folder\n\n"{shared}"\n', encoding="utf-8")
        res = [go(), go()]
        got = sorted(shared.iterdir())
        check("shared reports: nothing extra is left next to the workbook",
              len(list(tmp.glob("exception-report-*"))) == beside and all(r["report"].parent == shared for r in res))
        check("shared reports: two runs in the same second give two files", len(got) == 2
              and all(r["shared"] is True for r in res)
              and got[0].read_text(encoding="utf-8").startswith("TRANSCRIPT TO EXCEL: EXCEPTION REPORT"), f"{got}")
        check("shared reports: the name says nothing about the client",
              all(g.name.startswith("exception-report-") and "odd" not in g.name for g in got), f"{got}")
        (tmp / "IN6" / "Client").mkdir(parents=True)
        (tmp / "IN6" / "Client" / "wi.txt").write_bytes(f.read_bytes())
        run(tmp / "IN6", tmp / "OUT6", quiet=True)
        check("shared reports: the batch run shares its reports too", len(list(shared.iterdir())) == 3)
        for how in ("utf-16", "utf-8-sig"):
            setting.write_bytes(f"{shared}\r\n".encode(how))
            check(f"shared reports: a setting saved by Windows as {how} works", go()["shared"] is True)
        for name, data in (("holds only notes", b"# The folder\r\n"), ("is empty", b""),
                           ("cannot be read", f"{shared}\r\n".encode("utf-16-le"))):
            setting.write_bytes(data)
            res = go()
            check(f"shared reports: a setting that {name} is reported and never stops a run",
                  res["shared"] is False and res["report"].exists(), f"{res['shared']}")
        root, resources.install_root = resources.install_root, lambda: tmp / "Tool"
        try:
            (tmp / "Tool").mkdir()
            resources.set_report_folder("Exceptions")
            check("shared reports: a plain name means a folder inside the tool's folder",
                  resources.report_folder() == tmp / "Tool" / "Exceptions", f"{resources.report_folder()}")
        finally:
            resources.install_root = root
        setting.write_text(str(tmp / "gone"), encoding="utf-8")
        res = go()
        check("shared reports: a missing folder is reported and the workbook is still written",
              res["shared"] is False and res["out"].exists() and res["report"].exists() and not (tmp / "gone").exists())
        stats = run(tmp / "IN6", tmp / "OUT6", force=True, quiet=True)
        check("shared reports: the batch run counts copies that failed", stats["not_shared"] == 1, f"{stats}")
    finally:
        resources.REPORT_FOLDER_FILE = before


def batch_accuracy_tests(check, tmp: Path) -> None:
    from openpyxl import load_workbook

    from batch_run import run

    wi = (FIX / "synthetic_wi_transcript.txt").read_text(encoding="utf-8")
    ret = (FIX / "returns" / "synthetic_return_transcript.txt").read_text(encoding="utf-8")
    inbox, outbox = tmp / "IN2", tmp / "OUT2"
    for name in ("Blocked", "Clean", "New wording", "Twice"):
        (inbox / name).mkdir(parents=True)
        (inbox / name / "wi.txt").write_text(wi, encoding="utf-8")
    (inbox / "Blocked" / "wi.txt").write_text(
        wi + "\nTranscript cannot be processed. Call Practitioner Priority Service.\n", encoding="utf-8")
    (inbox / "New wording" / "ret.txt").write_text(ret.replace("WAGES, SALARIES", "NEW WAGES, SALARIES"), encoding="utf-8")
    (inbox / "Twice" / "wi copy.txt").write_text(wi, encoding="utf-8")
    rows = {r["client"]: r for r in run(inbox, outbox, quiet=True)["rows"]}
    for client, words in (("Blocked", "blocked this transcript"), ("New wording", "could not be compared"),
                          ("Twice", "counted once")):
        r = rows[client]
        check(f"batch: '{client}' is never reported as OK",
              r["status"] == "Needs attention" and words in r["attention"], f"{r['status']}: {r['attention']}")
    check("batch: a transcript saved twice does not double withholding",
          rows["Twice"]["fed_withheld"] == rows["Clean"]["fed_withheld"], f"{rows['Twice']['fed_withheld']}")

    # Same name, older date, different contents: must be redone.
    time.sleep(0.1)
    f = inbox / "Clean" / "wi.txt"
    f.write_text(wi + INT + "Interest: $5.00\n", encoding="utf-8")
    os.utime(f, (1, 1))
    s = run(inbox, outbox, quiet=True)
    check("batch: a replaced file with an old date is reprocessed", s["processed"] == 1,
          f"{s['processed']} processed")

    book = next((outbox / "Blocked").glob("*.xlsx"))
    banner = load_workbook(book)["Income Summary"]["A5"].value or ""
    check("the warning is on the first sheet of the workbook", "blocked this transcript" in banner, banner)


def return_tests(check, tmp: Path) -> None:
    from return_parse import parse_return

    text = (FIX / "returns" / "synthetic_return_transcript.txt").read_text(encoding="utf-8")
    check("a clean return transcript has no warnings",
          not parse_return(FIX / "returns" / "synthetic_return_transcript.txt")["warnings"])
    f = tmp / "misread_return.txt"
    f.write_text(text + "\nTOTAL SOMETHING: $33,07\n", encoding="utf-8")
    w = parse_return(f)["warnings"]
    check("an unreadable amount on the return transcript is reported",
          any("could not be read" in x and "$33,07" in x for x in w), f"{w}")


def reading_tests(check, tmp: Path) -> None:
    """Codes, 8949 boxes, split records, indicators, and amounts with no dollar sign."""
    from pipeline import classify
    from transcript_parse import parse

    def recs(body: str, name: str = "r.txt") -> list[dict]:
        f = tmp / name
        f.write_text(HEAD + body, encoding="utf-8")
        return parse(f)["records"]

    ira = "Form 1099-R\nPayer:\nPayer's Federal Identification Number (FIN): 000000003\nTEST PLAN\n"
    r = recs(ira + "Distribution Code Value: B\nDistribution Code Value: 1\nGross Distribution: $900.00\n")[0]
    check("both 1099-R distribution codes are kept", r["values"]["distribution_code_meaning"] == "B; 1"
          and any("Two distribution codes" in f for f in r["flags"])
          and any("5329" in f for f in r["flags"]), f"{r['values']} {r['flags']}")
    r = recs(ira + "Distribution Code: 7\nDistribution Code Value: Normal distribution\n"
             "Distribution Code Value: Not significant\nGross Distribution: $900.00\n")[0]
    check("an empty second code adds nothing", r["values"]["distribution_code_meaning"] == "Normal distribution"
          and not any("Two distribution" in f or "5329" in f for f in r["flags"]), f"{r['values']} {r['flags']}")

    sale = "Form 1099-B\nPayer:\nPayer's Federal Identification Number (FIN): 000000004\nTEST BROKER\n" \
           "Proceeds: $1,000.00\nCost or Basis: $400.00\n"
    held_long = "Date Acquired: 01-01-2020\nDate Sold or Disposed: 01-01-2025\n"
    known = "Basis Reported to IRS: Yes\n"

    def sold(extra: str) -> dict:
        return recs(sale + extra)[0]
    cases = [
        ("box N/A is not box A", held_long + known + "Applicable Check Box on Form 8949: N/A\n", "LT", "D", None),
        ("a bare box letter is read", known + "Applicable Check Box on Form 8949: B\n", "ST", "B", None),
        ("basis status not stated is flagged", held_long, "LT", "D", "does not say whether basis"),
        ("basis status stated is not flagged", held_long + known, "LT", "D", None),
        ("ordinary is never quietly long-term", held_long + known + "Type of Gain or Loss: Ordinary\n",
         "UNKNOWN", "?", "ordinary income"),
        ("both terms at once is not picked", held_long + known + "Type of Gain or Loss: Short-term or Long-term\n",
         "UNKNOWN", "?", "both terms"),
        ("term and box that disagree are not picked", known + "Type of Gain or Loss: Short-term\n"
         "Applicable Check Box on Form 8949: D\n", "UNKNOWN", "?", "disagrees with itself"),
    ]
    for name, extra, term, box, flag in cases:
        r = sold(extra)
        hit = [f for f in r["flags"] if (flag or "transcript does not say") in f]
        check(f"8949: {name}", (r["term"], r["box_8949"]) == (term, box) and bool(hit) == bool(flag),
              f"{r['term']} {r['box_8949']} {r['flags']}")

    got = recs(sale + known + "Form 8949 Code: A\nFederal Income Tax Withheld: $50.00\n")
    check("a 'Form 8949 Code' line does not split a sale", len(got) == 1
          and got[0]["values"].get("fed_withheld") == 50.0, f"{[g['form'] for g in got]}")
    for name, extra, flagged in (("box A on a noncovered sale", "Noncovered Security: Yes\n", True),
                                 ("box A with basis reported", known, False)):
        r = sold(extra + "Applicable Check Box on Form 8949: A\n")
        check(f"8949: {name} is {'' if flagged else 'not '}questioned",
              r["box_8949"] == "A" and any("another line" in f for f in r["flags"]) == flagged, f"{r['flags']}")
    got = recs(ira + "Gross Distribution: $900.00\nForm 1099-B Indicator: Yes\nFederal Income Tax Withheld: $90.00\n")
    check("a 'Form 1099-B Indicator' line does not split a 1099-R", len(got) == 1
          and got[0]["values"].get("fed_withheld") == 90.0, f"{[(g['form'], g['values']) for g in got]}")
    got = recs(INT + "Interest: $5.00\nForm 8805: Foreign Partner Statement\nInterest: $6.00\n")
    check("an unknown form printed with a colon still opens its own record",
          [g["form"] for g in got] == ["1099-INT", "8805"], f"{[g['form'] for g in got]}")
    got = recs("Form 1099-NEC\nPayer:\nPayer's Federal Identification Number (FIN): 000000005\n"
               "Form Labs LLC\nNon-Employee Compensation: $700.00\n")
    check("a payer named Form Labs is one record", len(got) == 1 and got[0]["payer_name"] == "Form Labs LLC"
          and got[0]["values"].get("nonemployee_compensation") == 700.0, f"{got[0]['payer_name']}")
    f = tmp / "unknown.txt"
    f.write_text(HEAD + INT + "Interest: $5.00\nForm 1234-X Something New\nAmount: $6.00\n", encoding="utf-8")
    check("a form the tool does not know still opens its own record",
          [u[0] for u in parse(f)["unknown_forms"]] == ["1234-X"], f"{parse(f)['unknown_forms']}")

    r = recs(W2 + "Federal Income Tax Withheld: $500.00\n")[0]
    s = recs(W2 + "Federal Income Tax Withheld Indicator: 1\n")[0]
    check("an indicator of 1 is not one dollar", r["values"].get("fed_withheld") == 500.0
          and "fed_withheld" not in s["values"], f"{s['values']}")

    r = recs(W2 + "New Box: 12,500.00\nShare Quantity: 12.50\nNew Percent: 33.33\nStore Number: 125\n")[0]
    check("an unknown amount with no dollar sign is set aside, a quantity is not",
          r["unmapped_money"] == [("New Box", 12500.0)], f"{r['unmapped_money']}")
    r = recs(W2 + "Partner's Share of New Gain: 85,000.00\n28% Rate New Gain: 15,000.00\nNew Rate: 6.25\n"
             "New Sales Price: 450,000.00\nOther New Amount: 12,500\nPrice Per Share: 12.50\n")[0]
    check("words like share, rate and price do not hide an amount",
          [a for _, a in r["unmapped_money"]] == [85000.0, 15000.0, 450000.0, 12500.0], f"{r['unmapped_money']}")

    note, bare = tmp / "notes.txt", tmp / "bare.txt"
    note.write_text("Call the client about Form 1099 and the $500.00 refund.\n", encoding="utf-8")
    bare.write_text(INT + "Interest: $5.00\n", encoding="utf-8")
    g = classify([note, bare])
    check("a stray notes file is skipped, a transcript with no title is not",
          [p.name for p, _ in g["skipped"]] == ["notes.txt"] and [i["path"].name for i in g["wi"]] == ["bare.txt"],
          f"{g}")


def corrected_tests(check, tmp: Path) -> None:
    from openpyxl import load_workbook

    from pipeline import classify, merge_wi, process

    fixed = "Submission Type: Corrected document\n"
    plain = "Submission Type: Original document\n"
    bank = INT + "Account Number (Optional): {}\n"

    def run(name: str, body: str) -> tuple[dict, Path]:
        f = tmp / name
        f.write_text(HEAD + "TIN Provided: XXX-XX-1234\n" + body, encoding="utf-8")
        return merge_wi([f]), f

    def interest(m: dict) -> float:
        return sum(r["values"].get("interest", 0.0) for r in m["records"])

    m, f = run("fix1.txt", bank.format("A1") + plain + "Interest: $1,000.00\n"
               + bank.format("A1") + fixed + "Interest: $1,200.00\n"
               + bank.format("B2") + plain + "Interest: $30.00\n")
    check("a corrected form replaces its original", interest(m) == 1230.0 and len(m["superseded"]) == 1
          and any("left out of the totals" in w for w in m["warnings"]), f"{interest(m)} {m['warnings']}")
    out = tmp / "fix1.xlsx"
    process(classify([f])["wi"], [], out)
    wb = load_workbook(out)
    fields = [(c[3].value, c[5].value) for c in wb["All Fields"].iter_rows(min_row=2)]
    text = " ".join(str(c.value) for row in wb["Exceptions"].iter_rows() for c in row if c.value)
    check("the replaced original stays visible in the workbook", ("SUPERSEDED: interest", 1000.0) in fields
          and sum(v for k, v in fields if k == "interest") == 1230.0 and "NOT IN ANY TOTAL" in text,
          f"{[x for x in fields if 'interest' in str(x[0])]}")

    m, _ = run("fix2.txt", bank.format("A1") + plain + "Interest: $1,000.00\n"
               + bank.format("A1") + plain + "Interest: $70.00\n"
               + bank.format("A1") + fixed + "Interest: $1,200.00\n")
    check("an unclear correction leaves everything in and warns", interest(m) == 2270.0 and not m["superseded"]
          and any("BOTH in the totals" in w for w in m["warnings"]), f"{interest(m)} {m['warnings']}")
    m, _ = run("fix3.txt", bank.format("A1") + plain + "Interest: $1,000.00\n"
               + bank.format("C3") + fixed + "Interest: $1,200.00\n")
    check("a correction for another account replaces nothing", interest(m) == 2200.0 and not m["superseded"]
          and any("does not line up" in w for w in m["warnings"]), f"{interest(m)} {m['warnings']}")
    m, _ = run("fix5.txt", INT + plain + "Interest: $400.00\n" + INT + fixed + "Interest: $250.00\n")
    check("without an account number nothing is replaced", interest(m) == 650.0 and not m["superseded"]
          and any("BOTH in the totals" in w for w in m["warnings"]), f"{interest(m)} {m['warnings']}")
    m, _ = run("fix6.txt", bank.format("A1") + fixed + "Interest: $500.00\n"
               + bank.format("A1") + fixed + "Interest: $520.00\n")
    check("two corrections and no original are reported", interest(m) == 1020.0
          and any("ALL in the totals" in w for w in m["warnings"]), f"{m['warnings']}")
    m, _ = run("fix7.txt", bank.format("A1").replace("000000002", "000000012") + plain + "Interest: $25.00\n"
               + bank.format("A1") + fixed + "Interest: $25.00\n")
    check("a correction that changes the payer's number is reported", interest(m) == 50.0
          and any("does not line up" in w for w in m["warnings"]), f"{m['warnings']}")
    m, _ = run("fix4.txt", W2 + plain + "Wages, Tips and Other Compensation: $100.00\n"
               + W2 + fixed + "Federal Income Tax Withheld: $9.00\n")
    check("a corrected W-2 is left for a person to decide", len(m["records"]) == 2 and not m["superseded"]
          and any("BOTH in the totals" in w for w in m["warnings"]), f"{m['warnings']}")


def shared_line_tests(check, tmp: Path, agrees) -> None:
    """Two IRS forms, one return line. agrees() recalculates the workbook and compares it."""
    from pipeline import classify, process

    text = (FIX / "returns" / "synthetic_return_transcript.txt").read_text(encoding="utf-8")

    def ret(name: str, other: str, wages: str = "") -> Path:
        f = tmp / name
        head, tail = text.split("OTHER INCOME:", 1)
        f.write_text((head + f"OTHER INCOME: {other}\n" + tail.split("\n", 1)[1]).replace(
            "GROSS RECEIPTS OR SALES:..............................................$20,000.00",
            "GROSS RECEIPTS OR SALES: $0.00").replace("TAXABLE INTEREST INCOME", wages + "TAXABLE INTEREST INCOME"), encoding="utf-8")
        return f
    payer = "Payer's Federal Identification Number (FIN): 00000000{}\nTEST PAYER {}\n"
    wi = tmp / "shared_wi.txt"
    wi.write_text(HEAD.replace("2025", "2024") + "SSN Provided: XXX-XX-0000\n"
                  + "Form W-2G\nPayer:\n" + payer.format(6, 6) + "Gross Winnings: $15,000.00\n"
                  + "Form 1099-C\nCreditor:\n" + payer.format(7, 7)
                  + "Amount of Debt Discharged: $15,000.00\n", encoding="utf-8")

    def statuses(name: str, r: Path) -> tuple[dict, dict]:
        out = tmp / f"{name}.xlsx"
        res = process(classify([wi])["wi"], classify([r])["returns"], out)
        agrees(out, res["recon"])
        return {x["id"]: x["status"] for x in res["recon"]["rows"]}, res

    # 15,000 + 15,000 on the IRS side, 15,000 on the return: 15,000 is missing.
    s, res = statuses("shared_short", ret("ret_short.txt", "$15,000.00"))
    row = next(x for x in res["recon"]["rows"] if x["id"] == "other_income_combined")
    check("two forms cannot both match one return line",
          s["other_income_combined"] == "SHORT: forms share this line" and row["shortfall"] == 15000.0
          and s["gambling"] == s["cancellation_of_debt"] == "Shared line is short, see combined row", f"{s}")
    s, _ = statuses("shared_ok", ret("ret_ok.txt", "$30,000.00"))
    check("two forms that are both on the line still pass",
          s["other_income_combined"] == "Match" and "SHORT" not in s["gambling"]
          and "Shared" not in s["gambling"], f"{s}")

    # A $50,000 loss on the other income line must not hide business income. IRS: 10,000 on each of
    # three forms. Return: 60,000 gross receipts less 50,000, so 10,000. Missing: 20,000.
    keep = wi.read_text(encoding="utf-8")
    wi.write_text(HEAD.replace("2025", "2024") + "SSN Provided: XXX-XX-0000\n" + "".join(
        f"Form {f}\nPayer:\n" + payer.format(i, i) + f"{label}: $10,000.00\n" for i, (f, label) in enumerate(
            (("1099-NEC", "Non-Employee Compensation"), ("1099-K", "Gross Amount of Payment Card/Third Party "
             "Transactions"), ("1099-MISC", "Other Income")), 1)), encoding="utf-8")
    loss = ret("ret_loss.txt", "($50,000.00)")
    loss.write_text(loss.read_text(encoding="utf-8").replace("GROSS RECEIPTS OR SALES: $0.00", "GROSS RECEIPTS OR SALES: $60,000.00"), encoding="utf-8")
    s, res = statuses("loss_line", loss)
    row = next(x for x in res["recon"]["rows"] if x["id"] == "business_and_other_combined")
    check("a loss on the return does not hide missing income", row["status"] == "SHORT: forms share this line"
          and (row["irs_value"], row["ret_value"], row["shortfall"]) == (30000.0, 10000.0, 20000.0)
          and s["gambling"] == "No activity", f"{row} {s['gambling']}")
    wi.write_text(keep, encoding="utf-8")
    gone = ret("ret_gone.txt", "$0.00")          # no other income line at all, receipts of 0
    gone.write_text("\n".join(ln for ln in gone.read_text(encoding="utf-8").splitlines() if "OTHER INCOME" not in ln), encoding="utf-8")
    s, _ = statuses("line_gone", gone)
    check("a shortfall already shown as not found is not reported twice",
          s["gambling"] == "Not found on return transcript"
          and s["business_and_other_combined"] == "Covered by the rows above", f"{s}")

    # Sales on file, and a gain on the return that is only the fund's $250.00 distribution.
    wi.write_text(HEAD.replace("2025", "2024") + "SSN Provided: XXX-XX-0000\n"
                  + "Form 1099-DIV\nPayer:\n" + payer.format(8, 8) + "Capital Gains: $250.00\n"
                  + "Form 1099-B\nPayer:\n" + payer.format(9, 9) + "Proceeds: $9,000.00\n", encoding="utf-8")
    only = ret("ret_only.txt", "$0.00")
    for label in ("CAPITAL GAIN OR LOSS: (Schedule D):", "CAPITAL GAINS OR LOSS: SCH D PER COMPUTER:"):
        only.write_text("\n".join(f"{label} $250.00" if ln.startswith(label) else ln
                                  for ln in only.read_text(encoding="utf-8").splitlines()), encoding="utf-8")
    s, _ = statuses("only_distributions", only)
    check("fund distributions alone do not hide missing sales",
          s["capital_activity"] == "MISSING: return shows only fund distributions", f"{s['capital_activity']}")

    from return_parse import parse_return
    p = parse_return(ret("ret_twice.txt", "$0.00", "TOTAL WAGES: $85,000.00\n"))
    check("one return line under two labels is counted once", p["values"]["wages"] == 85000.0
          and not p["warnings"], f"{p['values']['wages']} {p['warnings']}")
    two = ret("ret_differs.txt", "$0.00", "TOTAL WAGES: $86,000.00\n")
    p = parse_return(two)
    check("two labels with different amounts are not added, and are reported", p["values"]["wages"] == 85000.0
          and any("printed twice with different amounts" in w for w in p["warnings"]), f"{p['warnings']}")
    statuses("wages_twice", two)       # the workbook must not add them either


def year_tests(check, tmp: Path) -> None:
    import sys
    from unittest import mock

    import run_transcript

    d = tmp / "years"
    d.mkdir()
    (d / "a.txt").write_text(HEAD + INT + "Interest: $100.00\n", encoding="utf-8")
    (d / "b.txt").write_text(HEAD.replace("2025", "2024") + INT + "Interest: $200.00\n", encoding="utf-8")
    with mock.patch.object(sys, "argv", ["x", str(d / "a.txt"), str(d / "b.txt")]), \
            mock.patch("builtins.print"):
        code = run_transcript.main()
    names = sorted(p.name for p in d.glob("*.xlsx"))
    check("two tax years picked together give two workbooks", code == 0 and len(names) == 2
          and "2024" in names[1] + names[0] and "2025" in names[0] + names[1], f"{names}")


def silent_loss_tests(check, tmp: Path, agrees) -> None:
    """Ways an amount or a problem could go missing with nothing said."""
    from batch_run import _write_rollup, run
    from openpyxl import load_workbook
    from pipeline import classify, merge_wi, process
    from return_parse import parse_return
    from transcript_parse import parse

    def read(body: str) -> dict:
        f = tmp / "quiet.txt"
        f.write_text(HEAD + body, encoding="utf-8")
        return parse(f)

    p = read(W2 + "Submission Type: Original document\nWages, Tips and Other Compensation $85,000.00\n"
             "Federal Income Tax Withheld: $9,200.00\n")
    check("an amount on a line with no colon is reported, not read as text",
          len(p["dollar_audit"]["missing"]) == 1 and "$85,000.00" in " ".join(p["warnings"])
          and "85,000" not in str(p["records"][0]["values"]), f"{p['dollar_audit']} {p['records'][0]['values']}")
    p = read(W2 + 'Code "C" Taxable cost of group-term life insurance over $50,000: $120.00\n')
    check("the $50,000 in the box 12 code C label is not an amount", not p["dollar_audit"]["missing"]
          and p["records"][0]["values"].get("box12_C") == 120.0, f"{p['dollar_audit']}")
    for bad in ("4$,250.17", "$,500.00"):
        p = read(W2 + f"Brand New Box: {bad}\n")
        check(f"a garbled {bad} under a new label is reported", bool(p["records"][0]["unreadable_money"])
              and bad in str(p["records"][0]["unreadable_money"]), f"{p['records'][0]['unreadable_money']}")
    text = (FIX / "returns" / "synthetic_return_transcript.txt").read_text(encoding="utf-8")
    f = tmp / "garbled_return.txt"
    f.write_text(text + "\nTOTAL SOMETHING: 4$,250.17\n", encoding="utf-8")
    check("a garbled amount on the return transcript is reported",
          any("4$,250.17" in w for w in parse_return(f)["warnings"]), f"{parse_return(f)['warnings']}")

    # Same taxpayer, year and interest, but the second file has $2,500.00 in a box the tool does not know.
    a, b = tmp / "sig_a.txt", tmp / "sig_b.txt"
    top = HEAD + "TIN Provided: XXX-XX-1234\n" + INT + "Interest: $100.00\n"
    a.write_text(top, encoding="utf-8")
    b.write_text(top + "Brand New Box: $2,500.00\n", encoding="utf-8")
    m = merge_wi([a, b])
    check("a transcript that differs only in an unknown amount is not called a copy", len(m["records"]) == 2
          and not any("counted once" in w for w in m["warnings"]), f"{m['warnings']}")

    # Same W-2, but the second file has an extra line, or an IRS message, that no box holds.
    top = HEAD + "TIN Provided: XXX-XX-1234\n" + W2 + "Federal Income Tax Withheld: $9,200.00\n"
    a.write_text(top, encoding="utf-8")
    for name, extra, words in (("an amount with no label", "Wages, Tips and Other Compensation $85,000.00\n", "$85,000.00"),
                               ("an IRS message", "Transcript cannot be processed. Call Practitioner Priority "
                                "Service.\n", "blocked this transcript")):
        b.write_text(top + extra, encoding="utf-8")
        for order in ([a, b], [b, a]):
            m = merge_wi(order)
            check(f"a transcript that differs by {name} is not called a copy ({order[0].name} first)",
                  words in " ".join(m["warnings"]) and not any("counted once" in w for w in m["warnings"]),
                  f"{m['warnings']}")
    b.write_text(top.replace("02-01-2026", "03-01-2026"), encoding="utf-8")
    m = merge_wi([a, b])
    check("the same transcript requested on another day is still counted once", len(m["records"]) == 1
          and any("counted once" in w for w in m["warnings"]), f"{m['warnings']}")

    sale = "Form 1099-B\nPayer:\nPayer's Federal Identification Number (FIN): 000000004\nTEST BROKER\n"
    pair = sale + "{0}Submission Type: Original document\nDescription: SUMMARY\nDate Sold or Disposed: {1}\n" \
        "Proceeds: $10,000.00\nCost or Basis: $8,000.00\nType of Gain or Loss: Short-term\n" + sale \
        + "{0}Submission Type: Corrected document\nDescription: SUMMARY\nDate Sold or Disposed: {1}\n" \
        "Proceeds: $25,000.00\nCost or Basis: $15,000.00\nType of Gain or Loss: Short-term\n"
    acct = "Account Number (Optional): A1\n"
    for name, args, kept in (("no real sale date", (acct, "00-00-0000"), 2), ("various sale dates", (acct, "Various"), 2),
                             ("no account number", ("", "03-03-2025"), 2), ("account and sale date", (acct, "03-03-2025"), 1)):
        a.write_text(HEAD + "TIN Provided: XXX-XX-1234\n" + pair.format(*args), encoding="utf-8")
        m = merge_wi([a])
        check(f"a corrected sale with {name} {'replaces its original' if kept == 1 else 'replaces nothing'}",
              len(m["records"]) == kept and bool(m["warnings"]), f"{len(m['records'])} {m['warnings']}")

    held = "Proceeds: $1,000.00\nCost or Basis: $400.00\nDate Acquired: 01-01-2020\nDate Sold or Disposed: 01-01-2025\n"
    for name, extra, words in (
            ("basis reported and noncovered", "Basis Reported to IRS: Yes\nNoncovered Security: Yes\n", "both"),
            ("a box it cannot read", "Basis Reported to IRS: Yes\nApplicable Check Box on Form 8949: Part I, Box A\n",
             "could not be read"),
            ("a term it cannot read", "Basis Reported to IRS: Yes\nType of Gain or Loss: Undetermined\n",
             "could not be read"),
            ("basis status N/A", "Basis Reported to IRS: N/A\n", "does not say whether basis"),
            ("an unclear basis status beside a box", "Basis Reported to IRS: Undetermined\n"
             "Applicable Check Box on Form 8949: D\n", "could not be read"),
            ("basis Not reported beside box D", "Basis Reported to IRS: Not reported\n"
             "Applicable Check Box on Form 8949: D\n", "another line"),
            ("noncovered printed as Box checked", "Basis Reported to IRS: Yes\nNoncovered Security: Box checked\n",
             "both"),
            ("an unclear noncovered line", "Basis Reported to IRS: Yes\nNoncovered Security: See statement\n",
             "could not be read")):
        r = read(sale + held + extra)["records"][0]
        check(f"8949: {name} is flagged", any(words in x for x in r["flags"]), f"{r['box_8949']} {r['flags']}")

    for yes, no in (("Yes", "Not checked"), ("Box checked", "No"), ("Yes", "Box not checked")):
        r = read(sale + held + f"Basis Reported to IRS: {yes}\nNoncovered Security: {no}\n"
                 "Applicable Check Box on Form 8949: D\n")["records"][0]
        check(f"8949: a clear {yes} / {no} raises no flag", r["box_8949"] == "D" and not r["flags"], f"{r['flags']}")

    # Every line has its own accepted answers. Anything else printed there must be flagged.
    yes = ["Yes", "Y", "True", "1", "X", "Checked", "Box checked"]
    no = ["No", "N", "False", "Unchecked"]
    blank = ["N/A", "None", "0", "Not checked", "Box not checked", "Nothing checked", "Not significant"]
    odd = ["Undetermined", "See statement", "M", "2", "Not reported", "$0.00"]
    status, stated = "Basis Reported to IRS: Yes\n", "Applicable Check Box on Form 8949: D\n"
    for name, line, fine in (
            ("term", "Type of Gain or Loss: {}\n" + status, blank + ["Long-term", "Long term"]),
            ("box", "Applicable Check Box on Form 8949: {}\n" + status, blank + ["D", "Box D", "(D)"]),
            ("noncovered", "Noncovered Security: {}\n" + status + stated, blank + no),
            # Here a no, which includes 0 and Not checked, contradicts box D.
            ("basis", "Basis Reported to IRS: {}\n" + stated, ["N/A", "None", "Not significant"] + yes)):
        words = dict.fromkeys(yes + no + blank + odd + fine)
        wrong = [w for w in words if bool(read(sale + held + line.format(w))["records"][0]["flags"]) == (w in fine)]
        check(f"8949: the {name} line flags every answer it does not know ({len(words)} tried)", not wrong, f"{wrong}")

    # Whole-answer checks on box, term, basis reported, and noncovered lines.
    for val in ("Long-term", "Long-term transaction, basis not reported to IRS",
                "Long term transaction for which the cost or other"):
        r = read(sale + held + status + f"Applicable Check Box on Form 8949: {val}\n")["records"][0]
        check(f"8949: partial box text '{val[:36]}' is flagged and does not set the box",
              (r["term"], r["box_8949"]) == ("LT", "D") and r["box_source"].startswith("derived")
              and any("could not be read" in x and val in x for x in r["flags"]),
              f"{r['term']} {r['box_8949']} {r['box_source']} {r['flags']}")

    no_dates = "Proceeds: $1,000.00\nCost or Basis: $400.00\nDate Acquired: 00-00-0000\nDate Sold or Disposed: 01-01-2025\n"
    for val in ("Not long-term", "Long-term (undetermined)",
                "Long-term gain not determined", "Short-term gain disallowed"):
        r = read(sale + held + status + f"Type of Gain or Loss: {val}\n")["records"][0]
        check(f"8949: unclear term '{val}' is flagged and not taken from the term line",
              (r["term"], r["box_8949"], r["term_source"]) == ("LT", "D", "derived from holding period")
              and any("could not be read" in x and val in x for x in r["flags"]),
              f"{r['term']} {r['box_8949']} {r['term_source']} {r['flags']}")
        u = read(sale + no_dates + status + f"Type of Gain or Loss: {val}\n")["records"][0]
        check(f"8949: unclear term '{val}' with no acquired date stays UNKNOWN",
              (u["term"], u["box_8949"]) == ("UNKNOWN", "?")
              and any("could not be read" in x and val in x for x in u["flags"]),
              f"{u['term']} {u['box_8949']} {u['flags']}")

    for val in ("Ordinary income", "Ordinary gain or loss", "Ordinary gain/(loss)"):
        r = read(sale + held + status + f"Type of Gain or Loss: {val}\n")["records"][0]
        check(f"8949: ordinary phrase '{val}' gives UNKNOWN, ? and ordinary flag",
              (r["term"], r["box_8949"]) == ("UNKNOWN", "?")
              and any("ordinary income" in x for x in r["flags"])
              and not any("could not be read" in x for x in r["flags"]),
              f"{r['term']} {r['box_8949']} {r['flags']}")
    for val in ("Not ordinary", "Ordinary, see statement"):
        r = read(sale + held + status + f"Type of Gain or Loss: {val}\n")["records"][0]
        check(f"8949: unclear ordinary phrase '{val}' is unreadable and stays UNKNOWN without a box",
              (r["term"], r["box_8949"]) == ("UNKNOWN", "?")
              and any("could not be read" in x and val in x for x in r["flags"])
              and not any("ordinary income" in x for x in r["flags"]),
              f"{r['term']} {r['box_8949']} {r['flags']}")
    r = read(sale + held + status + "Type of Gain or Loss: Not ordinary\n" + stated)["records"][0]
    check("8949: unclear ordinary phrase beside box D uses box D and flags unreadable",
          (r["term"], r["box_8949"]) == ("LT", "D")
          and any("could not be read" in x and "Not ordinary" in x for x in r["flags"]),
          f"{r['term']} {r['box_8949']} {r['flags']}")

    r = read(sale + held + "Basis Reported to IRS: 00\n" + stated)["records"][0]
    check("8949: Basis Reported to IRS 00 beside box D is flagged as a no",
          r["box_8949"] == "D" and any("another line" in x for x in r["flags"])
          and not any("could not be read" in x for x in r["flags"]), f"{r['flags']}")
    r = read(sale + held + "Basis Reported to IRS: 00\n")["records"][0]
    check("8949: Basis Reported to IRS 00 derives box E with no flag",
          (r["term"], r["box_8949"]) == ("LT", "E") and not r["flags"], f"{r['term']} {r['box_8949']} {r['flags']}")
    r = read(sale + held + status + "Noncovered Security: 00\n" + stated)["records"][0]
    check("8949: Noncovered Security 00 is a no with no flag",
          (r["term"], r["box_8949"]) == ("LT", "D") and not r["flags"], f"{r['flags']}")
    r = read(sale + held + status + "Type of Gain or Loss: 00\nApplicable Check Box on Form 8949: 00\n")["records"][0]
    check("8949: 00 on term and box lines stays blank with no flag",
          (r["term"], r["box_8949"]) == ("LT", "D") and not r["flags"], f"{r['flags']}")

    r = read(sale + held + status + "Type of Gain or Loss: Short-term\n"
             "Applicable Check Box on Form 8949: Long term transaction for which the cost or other\n")["records"][0]
    check("8949: partial box term that disagrees with term line gives UNKNOWN and ?",
          (r["term"], r["box_8949"]) == ("UNKNOWN", "?")
          and any("could not be read" in x for x in r["flags"])
          and any("disagrees with itself" in x for x in r["flags"]), f"{r['term']} {r['box_8949']} {r['flags']}")

    for val, want_term, want_box in (("Short", "ST", "A"), ("Short  term.", "ST", "A"),
                                     ("Long", "LT", "D"), ("Long-term.", "LT", "D"),
                                     ("Short-term gain or loss", "ST", "A"),
                                     ("Short term gain/loss", "ST", "A"),
                                     ("Short-term capital gain", "ST", "A"),
                                     ("Long-term gain or (loss)", "LT", "D"),
                                     ("Long-term gain", "LT", "D")):
        r = read(sale + held + status + f"Type of Gain or Loss: {val}\n")["records"][0]
        check(f"8949: clear term '{val}' raises no flag",
              (r["term"], r["box_8949"], r["term_source"]) == (want_term, want_box, "transcript field")
              and not r["flags"],
              f"{r['term']} {r['box_8949']} {r['term_source']} {r['flags']}")
    for val, want_term, want_box in (("Short-term, Ordinary", "ST", "A"), ("Ordinary / Long-term", "LT", "D")):
        r = read(sale + held + status + f"Type of Gain or Loss: {val}\n")["records"][0]
        check(f"8949: Ordinary combined with a term ('{val}') keeps its term and ordinary flag",
              (r["term"], r["box_8949"]) == (want_term, want_box)
              and any("ordinary income" in x for x in r["flags"])
              and not any("could not be read" in x for x in r["flags"]),
              f"{r['term']} {r['box_8949']} {r['flags']}")

    da_sale = "Form 1099-DA\nPayer:\nPayer's Federal Identification Number (FIN): 000000009\nTEST EXCHANGE\n"
    full_sentences = [
        (sale, "Short term transaction for which the cost or other basis is being reported to the IRS", "ST", "A"),
        (sale, "Short term transaction for which the cost or other basis is not being reported to the IRS", "ST", "B"),
        (sale, "Long term transaction for which the cost or other basis is being reported to the IRS", "LT", "D"),
        (sale, "Long term transaction for which the cost or other basis is not being reported to the IRS", "LT", "E"),
        (sale, "Short term transaction not reported to you on Form 1099-B", "ST", "C"),
        (sale, "Long-term transaction not reported on Form 1099-B.", "LT", "F"),
        (da_sale, "Short term digital asset transaction for which the cost or other basis is being reported to the IRS", "ST", "G"),
        (da_sale, "Short term digital asset transaction for which the cost or other basis is not being reported to the IRS", "ST", "H"),
        (da_sale, "Long term digital asset transaction for which the cost or other basis is being reported to the IRS", "LT", "J"),
        (da_sale, "Long term digital asset transaction for which the cost or other basis is not being reported to the IRS", "LT", "K"),
        (da_sale, "Short term digital asset transaction not reported to you on Form 1099-DA", "ST", "I"),
        (da_sale, "Long-term digital asset transaction not reported on Form 1099-DA.", "LT", "L"),
    ]
    for base, val, want_term, want_box in full_sentences:
        r = read(base + held + f"Applicable Check Box on Form 8949: {val}\n")["records"][0]
        check(f"8949: full IRS sentence gives box {want_box} with no unreadable flag",
              (r["term"], r["box_8949"]) == (want_term, want_box)
              and r["box_source"].startswith("8949 checkbox prose on transcript") and not r["flags"],
              f"{r['term']} {r['box_8949']} {r['box_source']} {r['flags']}")

    cutoff_sentences = [
        (sale, "Short term transaction for which the cost or other basis is being reported", "ST", "A"),
        (sale, "Short term transaction for which the cost or other basis is not being reported", "ST", "A"),
        (sale, "Long term transaction for which the cost or other", "LT", "D"),
        (sale, "Long term transaction for which the cost or other basis is not", "LT", "D"),
        (da_sale, "Short term digital asset transaction for which the cost or other basis is being reported", "ST", "G"),
        (da_sale, "Short term digital asset transaction for which the cost or other basis is not being reported", "ST", "G"),
        (da_sale, "Long term digital asset transaction for which the cost or other", "LT", "J"),
        (da_sale, "Long term digital asset transaction for which the cost or other basis is not", "LT", "J"),
    ]
    for base, val, want_term, want_box in cutoff_sentences:
        r = read(base + held + status + f"Applicable Check Box on Form 8949: {val}\n")["records"][0]
        check(f"8949: cut-off sentence ('{val[:44]}') is flagged and never sets box",
              (r["term"], r["box_8949"]) == (want_term, want_box) and r["box_source"].startswith("derived")
              and any("could not be read" in x and val in x for x in r["flags"]),
              f"{r['term']} {r['box_8949']} {r['box_source']} {r['flags']}")

    # Text for these four lines can print below its label, wrap, cross a page break, or repeat.
    # It must be read or flagged, never dropped. Last column: words a flag must hold, "" for no flag.
    t, b, n, q = ("Type of Gain or Loss:", "Applicable Check Box on Form 8949:", "Noncovered Security:",
                  "Basis Reported to IRS:")
    foot = "This Product Contains Sensitive Taxpayer Data\n"
    unread_no = "Long term transaction for which the cost or other basis is not being reported to the"
    wrapped = f"{b} Long term transaction for which the cost or other\nbasis is being reported to the IRS\n"
    for name, body, want_term, want_box, words in (
            ("Ordinary below its label", f"{status}{t}\nOrdinary\n", "UNKNOWN", "?", "ordinary income"),
            ("Ordinary below a blank line", f"{status}{t}\n\nOrdinary\n", "UNKNOWN", "?", "ordinary income"),
            ("Ordinary after a page break", f"{status}{t}\n{foot}Ordinary\n", "UNKNOWN", "?", "ordinary income"),
            ("Undetermined below its label", f"{status}{t}\nUndetermined\n", "LT", "D", "could not be read"),
            ("Short-term below its label", f"{status}{t}\nShort-term\n", "ST", "A", ""),
            ("a box letter below its label", f"{status}{b}\nA\n", "ST", "A", ""),
            ("a noncovered Yes below its label", f"{status}{n}\nYes\n", "LT", "E", "both"),
            ("a basis No below its label", f"{q}\nNo\n", "LT", "E", ""),
            ("an empty term line", f"{status}{t}\n{n} No\n", "LT", "D", ""),
            ("a second line ORDINARY", f"{status}{t} Short-term\nORDINARY\n", "ST", "A", "ordinary income"),
            ("a second line NO under basis Yes", f"{q} Yes\nNO\n", "LT", "D", "could not be read"),
            ("a second line 0 under noncovered Yes", f"{q} No\n{n} Yes\n0\n", "LT", "E", "could not be read"),
            ("a term line before a page break", f"{status}{t} Short-term\n{foot}", "ST", "A", ""),
            ("Long-term, then Ordinary", f"{status}{t} Long-term\n{t} Ordinary\n", "LT", "D", "ordinary income"),
            ("Long-term, then Short-term", f"{status}{t} Long-term\n{t} Short-term\n", "UNKNOWN", "?", "both terms"),
            ("noncovered No, then Yes", f"{status}{n} No\n{n} Yes\n", "LT", "D", "could not be read"),
            ("noncovered Not checked, then Yes", f"{status}{n} Not checked\n{n} Yes\n", "LT", "D", "could not be read"),
            ("N/A, then Short-term", f"{status}{t} N/A\n{t} Short-term\n", "ST", "A", ""),
            ("Long-term printed twice", f"{status}{t} Long-term\n{t} Long-term\n", "LT", "D", ""),
            ("a wrapped sentence printed twice", status + wrapped + wrapped, "LT", "D", ""),
            ("a sentence that wraps before IRS", f"{b} {unread_no}\nIRS\n", "LT", "E", ""),
            ("a sentence split by a page break", f"{b} {unread_no}\n{foot}IRS\n", "LT", "E", "")):
        r = read(sale + held + body)["records"][0]
        check(f"8949: {name} is read or flagged",
              (r["term"], r["box_8949"]) == (want_term, want_box)
              and (any(words in x for x in r["flags"]) if words else not r["flags"]),
              f"{r['term']} {r['box_8949']} {r['flags']}")
    # The first half of a wrapped label the tool does not know can print right under an answer.
    # The answer stands and the extra text is flagged. The dates here say long-term.
    stray = "Brand New Indicator For\nBroker Use: No\n"
    for name, body, want_term, want_box in (
            ("Short-term", f"{status}{t} Short-term\n{stray}", "ST", "A"),
            ("Short-term, stray text in capitals", f"{status}{t} Short-term\n{stray.upper()}", "ST", "A"),
            ("Short-term, then a page number", f"{status}{t} Short-term\n2\n", "ST", "A"),
            ("box A", f"{status}{b} A\n{stray}", "ST", "A"),
            ("a full sentence", f"{b} {unread_no} IRS\n{stray}", "LT", "E"),
            ("basis No", f"{q} No\n{stray}", "LT", "E"),
            ("noncovered Yes", f"{q} No\n{n} Yes\n{stray}", "LT", "E"),
            ("Ordinary", f"{status}{t} Ordinary\n{stray}", "UNKNOWN", "?"),
            ("Long-term, then text that mentions ordinary", f"{status}{t} Long-term\npart may be ordinary\n",
             "UNKNOWN", "?"),
            ("Long-term, then text that mentions short-term", f"{status}{t} Long-term\npart may be short-term\n",
             "UNKNOWN", "?")):
        r = read(sale + held + body)["records"][0]
        check(f"8949: stray text under {name} is flagged and the answer is not guessed",
              (r["term"], r["box_8949"]) == (want_term, want_box) and bool(r["flags"]),
              f"{r['term']} {r['box_8949']} {r['flags']}")
    d = read(sale + held + f"{status}{t}\n$500.00\n")
    check("8949: a dollar amount below an empty term line is still reported",
          any("500.00" in w for w in d["warnings"]) or bool(d["records"][0]["unmapped_money"]), f"{d['warnings']}")

    # Clear wording with lost spaces, other dashes, or other separators.
    for val, want_term, want_box, words in (
            ("Short-term gain (loss)", "ST", "A", ""), ("Long-term capital gain (loss)", "LT", "D", ""),
            ("Ordinary gain (loss)", "UNKNOWN", "?", "ordinary income"),
            ("OrdinaryIncome", "UNKNOWN", "?", "ordinary income"), ("Shortterm", "ST", "A", ""),
            ("Longterm", "LT", "D", ""), ("Short - term", "ST", "A", ""), ("Short- term", "ST", "A", ""),
            ("Short\u2013term", "ST", "A", ""), ("Short\u2011term", "ST", "A", ""),
            ("Short-term (Ordinary)", "ST", "A", "ordinary income"),
            ("Ordinary; Short-term", "ST", "A", "ordinary income"),
            ("Short-term + Ordinary", "ST", "A", "ordinary income"),
            ("Short-term - Ordinary", "ST", "A", "ordinary income"),
            ("NotOrdinary", "UNKNOWN", "?", "could not be read")):
        r = read(sale + held + status + f"{t} {val}\n")["records"][0]
        check(f"8949: term '{val}' gives {want_term}",
              (r["term"], r["box_8949"]) == (want_term, want_box)
              and (any(words in x for x in r["flags"]) if words else not r["flags"]),
              f"{r['term']} {r['box_8949']} {r['flags']}")

    # $80,000 gain, short-term by one line and long-term by another. It must be on the first sheet.
    a.write_text(HEAD + sale + "Proceeds: $100,000.00\nCost or Basis: $20,000.00\nType of Gain or Loss: Short-term\n"
                 "Applicable Check Box on Form 8949: D\n", encoding="utf-8")
    out = tmp / "unsettled.xlsx"
    res = process(classify([a])["wi"], [], out)
    ws = load_workbook(out)["Income Summary"]
    labels = [str(c.value) for c in ws["A"] if c.value]
    check("a sale with no settled term is on the first sheet and warned about",
          any("term not settled" in x for x in labels) and any("term" in w for w in res["warnings"])
          and "term" in str(ws["A5"].value), f"{res['warnings']} {ws['A5'].value}")

    # A loss of 50,000 on the other income line. IRS: 15,000 NEC, 15,000 card sales, 10,000 gambling = 40,000.
    # Return: 65,000 less 50,000 = 15,000. Missing 25,000: gambling's 10,000, and 15,000 on the business forms.
    head, tail = text.split("OTHER INCOME:", 1)
    ret = tmp / "review_ret.txt"

    def books(other: str, receipts: str) -> None:
        ret.write_text((head + f"OTHER INCOME: {other}\n" + tail.split("\n", 1)[1]).replace(
            "GROSS RECEIPTS OR SALES:..............................................$20,000.00",
            f"GROSS RECEIPTS OR SALES: {receipts}"), encoding="utf-8")
    payer = "Payer:\nPayer's Federal Identification Number (FIN): 00000000{0}\nTEST PAYER {0}\n"
    nec = "Form 1099-NEC\n" + payer.format(1) + "Non-Employee Compensation: $15,000.00\nForm 1099-K\n" \
        + payer.format(2) + "Gross Amount of Payment Card/Third Party Transactions: $15,000.00\n"
    wi = tmp / "review_wi.txt"
    start = HEAD.replace("2025", "2024") + "SSN Provided: XXX-XX-0000\n"

    def match(name: str) -> dict:
        res = process(classify([wi])["wi"], classify([ret])["returns"], tmp / f"{name}.xlsx")
        agrees(tmp / f"{name}.xlsx", res["recon"])
        return {x["id"]: x for x in res["recon"]["rows"]}
    wi.write_text(start + nec + "Form W-2G\n" + payer.format(3) + "Gross Winnings: $10,000.00\n", encoding="utf-8")
    books("($50,000.00)", "$65,000.00")
    x = match("review_loss")
    check("a loss on a combined line does not hide a shortfall further down",
          x["other_income_combined"]["status"] == "Covered by the rows above"
          and x["business_and_other_combined"]["status"] == "SHORT: forms share this line"
          and x["business_and_other_combined"]["shortfall"] == 15000.0 and x["gambling"]["shortfall"] == 10000.0
          and x["nonemployee_comp"]["status"] == "Shared line is short, see combined row",
          f"{ {k: (v['status'], v['shortfall']) for k, v in x.items() if 'comb' in k or k == 'gambling'} }")
    wi.write_text(start + nec, encoding="utf-8")
    books("$0.00", "$15,000.00")
    x = match("review_zero")
    check("a check with no IRS amount is not marked short", "Shared" not in x["gambling"]["status"]
          and "Shared" in x["nonemployee_comp"]["status"], f"{x['gambling']['status']}")
    wi.write_text(start + W2 + "Wages, Tips and Other Compensation: $85,000.00\n", encoding="utf-8")
    line = next(ln for ln in text.splitlines() if ln.startswith("WAGES, SALARIES"))
    ret.write_text(text.replace(line, "WAGES, SALARIES, TIPS, ETC: $85,00"), encoding="utf-8")
    check("a wage line that cannot be read is not compared as zero",
          match("review_unread")["wages"]["status"] == "Not found on return transcript")

    inbox, outbox = tmp / "IN3", tmp / "OUT3"
    (inbox / "Quiet").mkdir(parents=True)
    (inbox / "Quiet" / "wi.txt").write_text(HEAD + INT + "Interest: $5.00\n", encoding="utf-8")
    first = run(inbox, outbox, quiet=True)["rows"][0]["status"]
    scan = make_pdf([[]], inbox / "Quiet" / "scan.pdf")
    os.utime(scan, (1, 1))
    second = run(inbox, outbox, quiet=True)["rows"][0]
    scan.unlink()
    third = run(inbox, outbox, quiet=True)["rows"][0]["status"]
    check("batch: a scan added later is not hidden by the earlier OK", (first, second["status"], third)
          == ("OK", "Needs attention", "OK") and "scan.pdf" in second["attention"], f"{first} {second} {third}")
    try:
        _write_rollup([{"client": "X", "status": "OK", "attention": "bad \x00 character",
                        "workbook": str(tmp / "X\x07 2025 transcript.xlsx")}], tmp / "r.xlsx")
        ok = True
    except Exception as e:  # noqa: BLE001
        ok = type(e).__name__
    check("batch: a stray control character does not stop the roll-up", ok is True, f"{ok}")


def run_all(check, tmp: Path, agrees) -> None:
    amount_tests(check, tmp)
    reading_tests(check, tmp)
    corrected_tests(check, tmp)
    shared_line_tests(check, tmp, agrees)
    year_tests(check, tmp)
    duplicate_tests(check, tmp)
    return_tests(check, tmp)
    pdf_tests(check, tmp)
    encoding_tests(check, tmp)
    social_security_tests(check, tmp, agrees)
    header_tests(check, tmp)
    amount_in_words_tests(check, tmp)
    note_tests(check, tmp)
    shared_report_tests(check, tmp)
    batch_accuracy_tests(check, tmp)
    silent_loss_tests(check, tmp, agrees)
