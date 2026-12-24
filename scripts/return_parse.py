"""
Read an IRS Tax Return Transcript (or the return section of a Record of Account).

The return transcript prints the filed return line by line, as
"LABEL: $amount", in sections: the main 1040 lines, then Schedule A, C, E, SE
and others as separate blocks whose headers look like
"Schedule C--Profit or Loss From Business (Occurrence #: 1)".

Output keeps every line (for the Return Transcript sheet) plus the subset that
maps to a key in reference/return_map.yaml (for the Return Match).

No network calls. Nothing leaves the machine.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

try:
    from resources import resource_path
    from transcript_parse import (DOLLAR_RE, INFO_FORM_LINE, _first_few, _norm, extract_text, sanitize,
                                  tax_period, to_money)
except ImportError:
    from .resources import resource_path
    from .transcript_parse import (DOLLAR_RE, INFO_FORM_LINE, _first_few, _norm, extract_text, sanitize,
                                  tax_period, to_money)

RETURN_MAP_PATH = resource_path("reference", "return_map.yaml")

# A line that ends in a dollar figure. The label is everything before it, so labels
# with colons inside ("TAXABLE INTEREST INCOME: SCH B:") stay whole.
MONEY_TAIL = re.compile(r"^(?P<label>.*?\S)\s*[:.]*\s*(?P<money>\(?-?\$\s*-?[\d,]+(?:\.\d{2})?\)?)\s*$")
TEXT_LINE = re.compile(r"^\s*(?P<label>[A-Za-z0-9][^:]{0,90}?)\s*:\s*\.*\s*(?P<value>.*)$")
SECTION_RE = re.compile(
    r"^\s*(?P<kind>Schedule|Form)\s+(?P<id>[A-Z0-9]+(?:-[A-Z0-9]{1,3})?)"
    r"\s*(?:--|[\u2013\u2014]|\s-\s)\s*(?P<title>.+)$", re.I)
OCCURRENCE_RE = re.compile(r"Occurrence\s*#?\s*:?\s*(\d+)", re.I)
SECTION_KEYS = {"A": "schedule_a", "C": "schedule_c", "E": "schedule_e", "F": "schedule_f",
                "SE": "schedule_se", "D": "schedule_d", "B": "schedule_b"}
YEAR_RE = re.compile(r"(19|20)\d\d")


def detect_type(lines: list[str]) -> str:
    """'wage_income', 'return', 'record_of_account', 'account', or 'unknown'."""
    head = " ".join(lines[:80]).lower()
    if "wage and income transcript" in head:
        return "wage_income"
    if "record of account" in head:
        return "record_of_account"
    if "tax return transcript" in head:
        return "return"
    if "account transcript" in head:
        return "account"
    return "unknown"


def sniff(path: Path) -> dict:
    """Cheap look at a file: its type, tax year, and the last four of its SSN."""
    lines, _ = extract_text(path, max_pages=2)
    kind = detect_type(lines)
    m = YEAR_RE.search(tax_period(lines) or "")
    year, last4 = m.group(0) if m else None, None
    for ln in lines[:80]:
        low = ln.lower()
        if last4 is None and re.search(r"\b(ssn|tin) provided\b", low):
            d = re.findall(r"\d", ln)
            if len(d) >= 4:
                last4 = "".join(d[-4:])
    if kind == "unknown" and path.suffix.lower() == ".txt" and any(INFO_FORM_LINE.match(ln) for ln in
                                                                   extract_text(path)[0]):
        kind = "wage_income"       # a text copy that lost its title line but has information returns
    return {"path": path, "type": kind, "year": year, "ssn_last4": last4}


def _load_map() -> dict:
    raw = yaml.safe_load(RETURN_MAP_PATH.read_text(encoding="utf-8"))
    out = {}
    for section, fields in raw.items():
        out[section] = {}
        for key, aliases in (fields or {}).items():
            for a in aliases:
                out[section].setdefault(_norm(a), key)
    return out


def _last4(value: str):
    d = re.findall(r"\d", value or "")
    return "".join(d[-4:]) if len(d) >= 4 else None


def parse_return(path: Path) -> dict:
    lines, warnings = extract_text(path)
    kind = detect_type(lines)
    rmap = _load_map()

    header = {"source_file": path.name, "kind": kind, "year": None, "tax_period_end": None,
              "filing_status": None, "form_number": None, "ssn_last4": None, "spouse_last4": None,
              "received_date": None}
    rows: list[dict] = []          # every line, for the Return Transcript sheet
    values: dict[str, float] = {}  # mapped keys, summed across repeated sections
    found: dict[str, str] = {}     # key -> label as printed
    main_amounts: dict[str, float] = {}
    section, section_title, occurrence = "main", "Form 1040", None
    repeats: list[str] = []        # a second line for a main 1040 figure
    unread: list[str] = []         # lines with a dollar amount that could not be read
    in_return = kind != "record_of_account"   # a Record of Account starts with account data

    for raw in lines:
        line = raw.rstrip()
        if not line.strip():
            continue
        low = line.lower()

        if kind == "record_of_account" and not in_return:
            if "filing status" in low or "wages, salaries" in low or "form number" in low:
                in_return = True
            else:
                continue

        sm = SECTION_RE.match(line)
        if sm and not MONEY_TAIL.match(line):
            sid = sm.group("id").upper()
            section = SECTION_KEYS.get(sid, f"{sm.group('kind').lower()}_{sid.lower()}") \
                if sm.group("kind").lower() == "schedule" else f"form_{sid.lower()}"
            section_title = line.strip()
            om = OCCURRENCE_RE.search(line)
            occurrence = om.group(1) if om else None
            continue

        mm = MONEY_TAIL.match(line)
        if mm:
            label = sanitize(mm.group("label").strip().rstrip(":. "))[0]
            amount = to_money(mm.group("money"))
            if amount is None:
                unread.append(sanitize(" ".join(line.split())[:80])[0])
            nl = _norm(label)
            key = None
            if "percomputer" not in nl and "verified" not in nl and "percomptr" not in nl:
                key = rmap.get(section, {}).get(nl)
            if key and section == "main" and amount is not None:
                # The main 1040 lines appear once per return. A second one is the same line under
                # another label (lines 1a and 1z, say), so it is shown but never added on.
                if key in main_amounts:
                    first = main_amounts[key]
                    if abs(first - amount) > 0.005:
                        repeats.append(f"'{found[key]}' ${first:,.2f} was used, '{label}' ${amount:,.2f} was not")
                    key = f"not counted, repeats {key}"
                else:
                    main_amounts[key] = amount
            # An amount that could not be read must not count as a zero in the workbook.
            rows.append({"section": section_title, "occurrence": occurrence, "label": label,
                         "key": f"not read, {key}" if key and amount is None else key, "amount": amount, "text": None})
            if key and key.startswith("not counted"):
                continue
            if key and amount is not None:
                values[key] = round(values.get(key, 0.0) + amount, 2)
                found.setdefault(key, label)
            continue

        if DOLLAR_RE.search(line):
            unread.append(sanitize(" ".join(line.split())[:80])[0])

        tm = TEXT_LINE.match(line)
        if tm:
            label = sanitize(tm.group("label").strip())[0]
            value = sanitize(tm.group("value").strip())[0]
            nl = _norm(label)
            hkey = rmap.get("header", {}).get(nl)
            if hkey == "tax_period_end" and not header["tax_period_end"]:
                header["tax_period_end"] = value
                y = YEAR_RE.search(value)
                header["year"] = y.group(0) if y else None
            elif hkey == "filing_status" and not header["filing_status"]:
                header["filing_status"] = value
            elif hkey == "form_number" and not header["form_number"]:
                header["form_number"] = value
            elif hkey == "ssn" and not header["ssn_last4"]:
                header["ssn_last4"] = _last4(value)
            elif hkey == "spouse_ssn" and not header["spouse_last4"]:
                header["spouse_last4"] = _last4(value)
            elif hkey == "received_date" and not header["received_date"]:
                header["received_date"] = value
            # Text lines (names, addresses, codes) are not kept: nothing needs them.
            continue

    if header["year"] is None:
        for ln in lines[:60]:
            if "tax period" in ln.lower():
                y = YEAR_RE.search(ln)
                if y:
                    header["year"] = y.group(0)
                    break

    if unread:
        warnings.append(f"{len(unread)} line(s) with a dollar amount could not be read and are not in the "
                        "Return Match: " + _first_few(unread) + ". Check the PDF.")
    if repeats:
        warnings.append(f"{len(repeats)} line(s) of the return are printed twice with different amounts: "
                        + _first_few(repeats) + ". Confirm which one belongs in the Return Match.")
    if not rows:
        warnings.append("No dollar lines were read from this return transcript.")

    return {"header": header, "rows": rows, "values": values, "found": found,
            "warnings": warnings}


def is_joint(filing_status: str | None) -> bool:
    fs = (filing_status or "").lower()
    return "joint" in fs or fs.strip() in {"2", "mfj"}
