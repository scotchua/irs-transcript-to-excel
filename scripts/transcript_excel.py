"""
Build the Excel workpaper from parsed transcript records.

Sheet order:
  Income Summary   roll-up crosswalk to the return, formula driven
  Capital Gains    1099-B consolidated by broker, term, and Form 8949 box
  8949 Detail      every 1099-B transaction
  <one per form>   W-2, 1099-INT, 1099-DIV, 1099-R, and so on
  Exceptions       every flagged record, all forms
  All Fields       normalized long table, the join target for all totals
  Unmapped Fields  captured but not mapped, so nothing is silently dropped
  Source Log       provenance and tie checks

Extracted transcript values are written as values. Every aggregation is an
Excel formula, so the workbook recalculates when a reviewer corrects a row.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

import yaml
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

try:
    from resources import app_version, install_root, resource_path, settings
except ImportError:
    from .resources import app_version, install_root, resource_path, settings

_S = settings()
ACCENT = str(_S["accent_color"]).lstrip("#")
ACCENT_LIGHT = str(_S["accent_light"]).lstrip("#")

ROLLUP_PATH = resource_path("reference", "income_rollup.yaml")

try:
    from ultratax_import import add_ultratax_sheets
except ImportError:
    from .ultratax_import import add_ultratax_sheets

MONEY = '$#,##0.00;($#,##0.00);-'
INTFMT = '#,##0;(#,##0);-'
DATEFMT = 'mm/dd/yyyy'
BASE = Font(name="Arial", size=10)
BOLD = Font(name="Arial", size=10, bold=True)
SMALL = Font(name="Arial", size=9, italic=True)
TITLE = Font(name="Arial", size=13, bold=True)
SECTION = Font(name="Arial", size=10, bold=True, color=ACCENT)
HDR_FILL = PatternFill("solid", fgColor=ACCENT)
HDR_FONT = Font(name="Arial", size=10, bold=True, color="FFFFFF")
SUB_FILL = PatternFill("solid", fgColor=ACCENT_LIGHT)
FLAG_FILL = PatternFill("solid", fgColor="FFF3CD")
THIN = Side(style="thin", color="BFBFBF")

BOX_LINE = {"A": "Sch D, Part I", "B": "Sch D, Part I", "C": "Sch D, Part I",
            "D": "Sch D, Part II", "E": "Sch D, Part II", "F": "Sch D, Part II",
            "G": "Sch D, Part I", "H": "Sch D, Part I", "I": "Sch D, Part I",
            "J": "Sch D, Part II", "K": "Sch D, Part II", "L": "Sch D, Part II",
            "?": "unassigned"}
BOX_DESC = {"A": "basis reported", "B": "basis not reported", "C": "not on 1099-B",
            "D": "basis reported", "E": "basis not reported", "F": "not on 1099-B",
            "G": "digital, basis reported", "H": "digital, basis not reported",
            "I": "digital, not on 1099-DA", "J": "digital, basis reported",
            "K": "digital, basis not reported", "L": "digital, not on 1099-DA",
            "?": "undetermined"}

# Carried on the record for grouping and display only. Never tabulated, and the
# taxpayer identifier never leaves the Source Log, where only the last four appear.
NEVER_TABULATE = {"payer_name", "payer_tin", "recipient_tin"}

DISCLAIMER = ("Draft workpaper for licensed review. Transcript data reflects what payers reported "
              "to the IRS as of the request date and is not a substitute for source documents or "
              "taxpayer records.")


_ILLEGAL_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _safe(value):
    """Last line of defence. openpyxl raises on control characters in strings."""
    if isinstance(value, str):
        v = _ILLEGAL_XML.sub("\ufffd", value)
        return v[:32000] if len(v) > 32000 else v   # Excel cell limit is 32767
    return value


def _put(ws, row, column, value):
    c = ws.cell(row=row, column=column, value=_safe(value))
    c.font = BASE
    return c


def _missing_banner(ws, cell, unknown, unmapped_money=(), warnings=(), across="E"):
    """Loud warning when something on the transcript did not reach the totals.

    Without it, a reviewer would trust an understated Income Summary.
    """
    if not unknown and not unmapped_money and not warnings:
        return
    msgs = []
    if unknown:
        parts = ", ".join(f"{n} Form {d}" for d, n in unknown)
        msgs.append(f"{parts} record(s) have no field map")
    if unmapped_money:
        tot = sum(a for a in unmapped_money)
        msgs.append(f"{len(unmapped_money)} dollar amount(s) totaling ${tot:,.2f} could not be "
                    f"placed in a box")
    text = ""
    if msgs:
        text = ("NOT IN ANY TOTAL: " + "; ".join(msgs) + ". Work them from the PDF. They are "
                "listed on the Exceptions and All Fields sheets. ")
    if warnings:
        text += f"CHECK FIRST: {warnings[0]}"
        if len(warnings) > 1:
            text += f" Plus {len(warnings) - 1} more, listed on the Source Log."
    ws[cell] = _safe(text.strip())
    # Wrap across the table, so the whole message shows without clicking the cell.
    row = ws[cell].row
    ws.merge_cells(f"{cell}:{across}{row}")
    ws[cell].alignment = Alignment(wrap_text=True, vertical="top")
    ws.row_dimensions[row].height = 14 * (len(text) // 110 + 1)
    ws[cell].font = Font(name="Arial", size=10, bold=True, color="C00000")
    ws[cell].fill = PatternFill("solid", fgColor="FDE9E7")


def _hdr(ws, cols, row=1):
    for i, (name, width) in enumerate(cols, 1):
        c = ws.cell(row=row, column=i, value=name)
        c.font, c.fill = HDR_FONT, HDR_FILL
        c.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.row_dimensions[row].height = 30


ACRONYMS = {"ss", "ira", "sep", "simple", "hsa", "msa", "rmd", "oid", "cusip",
            "fmv", "irr", "nec", "misc", "usa", "us", "199a", "409a", "1250",
            "1202", "1256", "8949"}


def _pretty(field: str) -> str:
    words = [w.upper() if w.lower() in ACRONYMS else w for w in field.split("_")]
    out = " ".join(words)
    return out[0].upper() + out[1:] if out else out


def _label_for(field: str, subset: list) -> str:
    """Prefer the label as printed on the transcript over a prettified field name."""
    counts: dict[str, int] = {}
    for r in subset:
        lbl = (r.get("printed") or {}).get(field)
        if lbl:
            counts[lbl] = counts.get(lbl, 0) + 1
    if counts:
        return max(counts.items(), key=lambda kv: kv[1])[0]
    return _pretty(field)


def build(parsed: dict, out_path: Path, recon: dict | None = None) -> Path:
    recs = parsed["records"]
    types = parsed.get("types", {})
    titles = parsed.get("titles", {})
    CAP = {"1099-B", "1099-DA"}
    b_recs = [r for r in recs if r["form"] in CAP]
    others = [r for r in recs if r["form"] not in CAP]
    unknown = parsed.get("unknown_forms") or []
    stray = [a for r in recs for _, a in r.get("unmapped_money", [])]
    # SUMIFS treats ~ * ? in a criteria string as escape and wildcard characters, and
    # masked or invalid TINs contain them. Join Detail to Capital Gains on a plain
    # integer instead, so no payer text can ever change which rows are summed.
    order = sorted({r["group_key"]: (r["payer_name"], r["term"] != "ST", r["box_8949"])
                    for r in b_recs}.items(), key=lambda kv: kv[1])
    gid = {k: i for i, (k, _) in enumerate(order, 1)}
    for r in b_recs:
        r["_gid"] = gid[r["group_key"]]

    wb = Workbook()
    wb.remove(wb.active)

    ws_all = wb.create_sheet("All Fields")
    superseded = parsed.get("superseded") or []
    all_end = _all_fields(ws_all, recs, types, superseded)

    ws_cg = wb.create_sheet("Capital Gains")
    ws_det = wb.create_sheet("8949 Detail")
    det_end = _detail(ws_det, b_recs)
    warns = parsed.get("warnings") or []
    cg_cells = _capital_gains(ws_cg, b_recs, parsed["header"], det_end, unknown, stray, warns)
    ut_names = (add_ultratax_sheets(wb, b_recs, _put, HDR_FONT, HDR_FILL)
                if _S.get("ultratax_import_sheets") else [])

    form_sheets = {}
    for desig in sorted({r["form"] for r in others}):
        subset = [r for r in others if r["form"] == desig]
        name = desig[:31]
        ws = wb.create_sheet(name)
        form_sheets[desig] = (name, _form_sheet(ws, desig, subset, types, titles))

    ws_inc = wb.create_sheet("Income Summary")
    _income_summary(ws_inc, parsed["header"], all_end, cg_cells, unknown, stray, warns)

    ws_exc = wb.create_sheet("Exceptions")
    _exceptions(ws_exc, recs + superseded)

    ws_unm = wb.create_sheet("Unmapped Fields")
    _unmapped(ws_unm, parsed)

    ws_log = wb.create_sheet("Source Log")
    _source_log(ws_log, parsed, b_recs, others, all_end, form_sheets, types, det_end, ut_names)

    rm_names = []
    if recon is not None:
        try:
            from reconcile_excel import add_return_sheets
        except ImportError:
            from .reconcile_excel import add_return_sheets
        rm_names = add_return_sheets(wb, recon, all_end, _put, HDR_FONT, HDR_FILL, TITLE, SMALL,
                                     BOLD, MONEY)

    order = ["Income Summary"] + rm_names[:1] + ["Capital Gains", "8949 Detail"] + ut_names + \
            [n for n, _ in form_sheets.values()] + \
            ["Exceptions", "All Fields"] + rm_names[1:] + ["Unmapped Fields", "Source Log"]
    wb._sheets = [wb[n] for n in order if n in wb.sheetnames]

    wb.save(out_path)
    return out_path


# ------------------------------------------------------------- All Fields

def _all_fields(ws, recs, types, superseded=()) -> int:
    """Normalized long table. Single join target for every total. Originals replaced by a
    corrected form are listed under "SUPERSEDED: <field>", which no total picks up."""
    ws.sheet_view.showGridLines = False
    _hdr(ws, [("Form", 12), ("Payer / Employer", 32), ("Payer TIN", 14),
              ("Field", 30), ("Type", 8), ("Amount", 16), ("Text or Date Value", 30),
              ("Label as printed on transcript", 46)])
    row = 2
    for r, prefix in [(r, "") for r in recs] + [(r, "SUPERSEDED: ") for r in superseded]:
        for field, value in r["values"].items():
            if field in NEVER_TABULATE:
                continue
            vtype = types.get(r["form"], {}).get(field, "text")
            printed = (r.get("printed") or {}).get(field, "")
            _put(ws, row, 1, r["form"])
            _put(ws, row, 2, r["payer_name"])
            _put(ws, row, 3, r["payer_tin"])
            _put(ws, row, 4, prefix + field)
            _put(ws, row, 5, vtype)
            if vtype == "money":
                c = ws.cell(row=row, column=6, value=value)
                c.font, c.number_format = BASE, MONEY
            elif isinstance(value, date):
                c = ws.cell(row=row, column=7, value=value)
                c.font, c.number_format = BASE, DATEFMT
            else:
                _put(ws, row, 7, str(value))
            _put(ws, row, 8, printed)
            row += 1
        for lbl, amt in r.get("unmapped_money", []):
            _put(ws, row, 1, r["form"])
            _put(ws, row, 2, r["payer_name"])
            _put(ws, row, 3, r["payer_tin"])
            _put(ws, row, 4, f"{prefix}UNMAPPED: {lbl}")
            _put(ws, row, 5, "money")
            c = ws.cell(row=row, column=6, value=amt)
            c.font, c.number_format = BASE, MONEY
            _put(ws, row, 8, lbl)
            row += 1
    if row == 2:
        ws.cell(row=2, column=1, value="No fields parsed.").font = BASE
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:H{max(row - 1, 2)}"
    return max(row - 1, 2)


# ------------------------------------------------------------- 8949 detail

DETAIL_COLS = [
    ("Group #", 9), ("Broker / Payer", 30), ("Payer TIN", 13), ("Term", 7),
    ("8949 Box", 9), ("Property Description", 34), ("CUSIP", 12),
    ("Date Acquired", 13), ("Date Sold", 12), ("Proceeds", 14),
    ("Cost or Other Basis", 16), ("Wash Sale Disallowed", 16),
    ("Accrued Mkt Discount", 16), ("Realized Gain/(Loss)", 16),
    ("Adjusted Gain/(Loss)", 16), ("Fed Tax Withheld", 14),
    ("Term Source", 26), ("Box Source", 30), ("Review Flags", 60),
]


def _detail(ws, b_recs) -> int:
    ws.sheet_view.showGridLines = False
    _hdr(ws, DETAIL_COLS)
    for i, r in enumerate(b_recs, start=2):
        vals = [r["_gid"], r["payer_name"], r["payer_tin"], r["term"], r["box_8949"],
                r["description"], r["cusip"],
                r["date_acquired"] if isinstance(r["date_acquired"], date) else (r["date_acquired"] or ""),
                r["date_sold"] if isinstance(r["date_sold"], date) else (r["date_sold"] or ""),
                r["proceeds"], r["cost_basis"], r["wash_sale"], r["accrued_market_discount"],
                None, None, r["fed_withheld"], r["term_source"], r["box_source"],
                "; ".join(r["flags"])]
        for j, v in enumerate(vals, 1):
            _put(ws, i, j, v)
        ws.cell(row=i, column=14).value = f'=IF(OR(J{i}="",K{i}=""),"",J{i}-K{i})'
        ws.cell(row=i, column=15).value = f'=IF(N{i}="","",N{i}+L{i})'
        for col in (10, 11, 12, 13, 14, 15, 16):
            ws.cell(row=i, column=col).number_format = MONEY
        for col in (8, 9):
            if isinstance(ws.cell(row=i, column=col).value, date):
                ws.cell(row=i, column=col).number_format = DATEFMT
        if r["flags"]:
            ws.cell(row=i, column=19).fill = FLAG_FILL
        ws.cell(row=i, column=19).alignment = Alignment(wrap_text=True, vertical="top")

    last = max(len(b_recs) + 1, 2)
    tr = last + 2
    ws.cell(row=tr, column=2, value="Total, all transactions").font = BOLD
    for col in (10, 11, 12, 13, 15, 16):
        L = get_column_letter(col)
        c = ws.cell(row=tr, column=col, value=f"=SUM({L}2:{L}{last})")
        c.font, c.number_format = BOLD, MONEY
        c.border = Border(top=THIN)
    ws.freeze_panes = "F2"
    ws.auto_filter.ref = f"A1:S{last}"
    return last


# ------------------------------------------------------------ capital gains

def _capital_gains(ws, b_recs, header, det_end, unknown=(), stray=(), warnings=()) -> dict:
    ws.sheet_view.showGridLines = False
    D = "'8949 Detail'"

    ws["A1"] = "Capital Gain and Loss Consolidation, Forms 1099-B and 1099-DA"
    _missing_banner(ws, "A4", unknown, stray, warnings, across="I")
    ws["A1"].font = TITLE
    ws["A2"] = (f"Source: IRS {header.get('transcript_type') or 'transcript'}, tax period "
                f"{header.get('tax_period') or 'not stated'}, file {header.get('source_file')}")
    ws["A2"].font = SMALL
    ws["A3"] = DISCLAIMER
    ws["A3"].font = Font(name="Arial", size=9, italic=True, color=ACCENT)

    cols = [("Broker / Payer", 32), ("Payer TIN", 13), ("Term", 7), ("8949 Box", 9),
            ("Box Meaning", 20), ("Schedule D", 14), ("Txns", 7), ("Proceeds", 15),
            ("Cost or Other Basis", 17), ("Wash Sale Disallowed", 17),
            ("Accrued Mkt Discount", 17), ("Adjusted Gain/(Loss)", 17),
            ("Fed Tax Withheld", 15), ("Txns Missing Basis", 14)]
    h = 5
    _hdr(ws, cols, row=h)

    keys = {}
    for r in b_recs:
        keys.setdefault(r["_gid"], (r["payer_name"], r["payer_tin"], r["term"], r["box_8949"]))
    ordered = sorted(keys.items())

    row = h + 1
    first = row
    ws.column_dimensions["P"].hidden = True
    for _key, (payer, tin, term, box) in ordered:
        for col, val in ((1, payer), (2, tin), (3, term), (4, box),
                         (5, BOX_DESC.get(box, "")), (6, BOX_LINE.get(box, ""))):
            ws.cell(row=row, column=col, value=val).font = BASE
        _put(ws, row, 16, _key)
        crit = f'{D}!$A$2:$A${det_end},$P{row}'
        c = ws.cell(row=row, column=7, value=f'=COUNTIFS({crit})')
        c.font, c.number_format = BASE, INTFMT
        for out_col, src in ((8, "J"), (9, "K"), (10, "L"), (11, "M"), (12, "O"), (13, "P")):
            c = ws.cell(row=row, column=out_col,
                        value=f'=SUMIFS({D}!${src}$2:${src}${det_end},{crit})')
            c.font, c.number_format = BASE, MONEY
        c = ws.cell(row=row, column=14,
                    value=f'=COUNTIFS({crit},{D}!$K$2:$K${det_end},"")')
        c.font, c.number_format = BASE, INTFMT
        row += 1
    last = row - 1
    if last < first:
        ws.cell(row=first, column=1, value="No Form 1099-B or 1099-DA records on this transcript.").font = BASE
        last = first

    def band(label, term, r):
        ws.cell(row=r, column=1, value=label).font = BOLD
        for col in range(1, 15):
            ws.cell(row=r, column=col).fill = SUB_FILL
        for col in (7, 8, 9, 10, 11, 12, 13, 14):
            L = get_column_letter(col)
            f = (f'=SUMIF($C${first}:$C${last},"{term}",{L}${first}:{L}${last})' if term
                 else f'=SUM({L}${first}:{L}${last})')
            c = ws.cell(row=r, column=col, value=f)
            c.font, c.border = BOLD, Border(top=THIN)
            c.number_format = MONEY if col not in (7, 14) else INTFMT

    r = last + 2
    band("Short-term total, Schedule D Part I", "ST", r)
    band("Long-term total, Schedule D Part II", "LT", r + 1)
    band("Unclassified, assign before filing", "UNKNOWN", r + 2)
    band("Grand total, all 1099-B and 1099-DA transactions", None, r + 3)

    tie = r + 5
    ws.cell(row=tie, column=1, value="Tie check, this sheet vs 8949 Detail proceeds").font = BOLD
    ws.cell(row=tie, column=8, value=f'=H{r+3}-SUM({D}!$J$2:$J${det_end})').number_format = MONEY
    ws.cell(row=tie, column=9, value=f'=IF(ROUND(H{tie},2)=0,"TIES","OUT OF BALANCE")').font = BOLD
    ws.freeze_panes = f"A{h+1}"

    return {"capgains_st": f"'Capital Gains'!$L${r}",
            "capgains_lt": f"'Capital Gains'!$L${r + 1}",
            "capgains_unknown": f"'Capital Gains'!$L${r + 2}",
            "capgains_proceeds": f"'Capital Gains'!$H${r + 3}"}


# ------------------------------------------------------------- income roll-up

def _income_summary(ws, header, all_end, cg, unknown=(), stray=(), warnings=()) -> None:
    ws.sheet_view.showGridLines = False
    A = "'All Fields'"
    spec = yaml.safe_load(ROLLUP_PATH.read_text(encoding="utf-8"))

    ws.column_dimensions["A"].width = 52
    ws.column_dimensions["B"].width = 48
    ws.column_dimensions["C"].width = 10
    ws.column_dimensions["D"].width = 18
    ws.column_dimensions["E"].width = 10

    ws["A1"] = "Income Summary, all forms on transcript"
    _missing_banner(ws, "A5", unknown, stray, warnings)
    ws["A1"].font = TITLE
    ws["A2"] = (f"Source: IRS {header.get('transcript_type') or 'transcript'}, tax period "
                f"{header.get('tax_period') or 'not stated'}, requested "
                f"{header.get('request_date') or 'not stated'}, file {header.get('source_file')}")
    ws["A2"].font = SMALL
    ws["A3"] = DISCLAIMER
    ws["A3"].font = Font(name="Arial", size=9, italic=True, color=ACCENT)
    ws["A4"] = ("Destinations name the form or schedule, not a line number. Line numbers move "
                "between tax years. Rows marked M are memo only and are excluded from subtotals.")
    ws["A4"].font = SMALL

    row = 6
    for section in spec["sections"]:
        ws.cell(row=row, column=1, value=section["name"]).font = SECTION
        row += 1
        for col, name in ((1, "Item"), (2, "Where it goes"), (3, "# Sources"),
                          (4, "Amount"), (5, "Memo")):
            c = ws.cell(row=row, column=col, value=name)
            c.font, c.fill = HDR_FONT, HDR_FILL
            c.alignment = Alignment(vertical="center", wrap_text=True)
        row += 1
        first = row
        for item in section["rows"]:
            memo = bool(item.get("memo"))
            ws.cell(row=row, column=1, value=item["label"]).font = BASE
            ws.cell(row=row, column=2, value=item["destination"]).font = BASE

            if item.get("ref"):
                ws.cell(row=row, column=3, value="see Capital Gains").font = SMALL
                amt = f'={cg[item["ref"]]}'
            else:
                parts, counts = [], []
                for form, field in item["sources"]:
                    if form == "__ANY__":
                        parts.append(f'SUMIF({A}!$D$2:$D${all_end},"{field}",{A}!$F$2:$F${all_end})')
                        counts.append(f'COUNTIFS({A}!$D$2:$D${all_end},"{field}",'
                                      f'{A}!$F$2:$F${all_end},"<>0")')
                    else:
                        parts.append(f'SUMIFS({A}!$F$2:$F${all_end},{A}!$A$2:$A${all_end},'
                                     f'"{form}",{A}!$D$2:$D${all_end},"{field}")')
                        counts.append(f'COUNTIFS({A}!$A$2:$A${all_end},"{form}",'
                                      f'{A}!$D$2:$D${all_end},"{field}",'
                                      f'{A}!$F$2:$F${all_end},"<>0")')
                c = ws.cell(row=row, column=3, value="=" + "+".join(counts))
                c.font, c.number_format = BASE, INTFMT
                amt = "=" + "+".join(parts)

            c = ws.cell(row=row, column=4, value=amt)
            c.font, c.number_format = BASE, MONEY
            ws.cell(row=row, column=5, value="M" if memo else "").font = BASE
            ws.cell(row=row, column=6, value=0 if memo else 1).font = BASE
            row += 1
        last = row - 1
        if section.get("subtotal", True):
            label = section.get("subtotal_label") or f"Subtotal, {section['name'].lower()}"
            ws.cell(row=row, column=1, value=label).font = BOLD
            c = ws.cell(row=row, column=4,
                        value=f'=SUMIF($F${first}:$F${last},1,$D${first}:$D${last})')
            c.font, c.number_format = BOLD, MONEY
            for col in range(1, 6):
                ws.cell(row=row, column=col).fill = SUB_FILL
                ws.cell(row=row, column=col).border = Border(top=THIN)
        else:
            ws.cell(row=row, column=1,
                    value="No subtotal. These items are not additive.").font = SMALL
        row += 3

    ws.cell(row=row, column=1, value="Not in any total above").font = SECTION
    row += 1
    ws.cell(row=row, column=1,
            value="Dollar amounts the tool could not place in a box").font = BOLD
    ws.cell(row=row, column=2, value="Work from the PDF; see Exceptions").font = BASE
    c = ws.cell(row=row, column=3, value=f'=COUNTIF({A}!$D$2:$D${all_end},"UNMAPPED:*")')
    c.font, c.number_format = BOLD, INTFMT
    c = ws.cell(row=row, column=4, value=f'=SUMIF({A}!$D$2:$D${all_end},"UNMAPPED:*",{A}!$F$2:$F${all_end})')
    c.font, c.number_format = BOLD, MONEY
    ws.column_dimensions["F"].hidden = True
    ws.freeze_panes = "A6"


# ---------------------------------------------------------------- form sheets

def _form_sheet(ws, desig, subset, types, titles) -> dict:
    """One row per information return. Returns {field: total_cell} for tie checks."""
    ws.sheet_view.showGridLines = False
    ftypes = types.get(desig, {})
    present = []
    for vtype in ("money", "date", "text"):
        for field in ftypes:
            if ftypes[field] == vtype and any(field in r["values"] for r in subset):
                present.append((field, vtype))
    present = [(f, t) for f, t in present if f not in NEVER_TABULATE]

    ws["A1"] = f"Form {desig}, {titles.get(desig, '')}".rstrip(", ")
    ws["A1"].font = TITLE
    ws["A2"] = f"{len(subset)} form(s) on this transcript. {DISCLAIMER}"
    ws["A2"].font = SMALL

    cols = [("Payer / Employer", 32), ("Payer TIN", 14), ("Submission", 12)]
    cols += [(_label_for(f, subset), 18 if t == "money" else 22) for f, t in present]
    cols += [("Review Flags", 55)]
    h = 4
    _hdr(ws, cols, row=h)

    row = h + 1
    for r in subset:
        _put(ws, row, 1, r["payer_name"])
        _put(ws, row, 2, r["payer_tin"])
        _put(ws, row, 3, r["values"].get("submission_type", ""))
        for j, (field, vtype) in enumerate(present, start=4):
            val = r["values"].get(field)
            c = _put(ws, row, j, val)
            if vtype == "money":
                c.number_format = MONEY
            elif isinstance(val, date):
                c.number_format = DATEFMT
        fc = _put(ws, row, 4 + len(present), "; ".join(r["flags"]))
        fc.alignment = Alignment(wrap_text=True, vertical="top")
        if r["flags"]:
            fc.fill = FLAG_FILL
        row += 1

    last = row - 1
    total_row = row + 1
    ws.cell(row=total_row, column=1, value=f"Total, {len(subset)} form(s)").font = BOLD
    totals = {}
    for j, (field, vtype) in enumerate(present, start=4):
        if vtype != "money":
            continue
        L = get_column_letter(j)
        c = ws.cell(row=total_row, column=j, value=f"=SUM({L}{h+1}:{L}{last})")
        c.font, c.number_format = BOLD, MONEY
        c.border = Border(top=THIN)
        totals[field] = f"'{ws.title}'!${L}${total_row}"
    ws.freeze_panes = f"A{h+1}"
    return totals


# ---------------------------------------------------------------- exceptions

def _exceptions(ws, recs) -> None:
    ws.sheet_view.showGridLines = False
    _hdr(ws, [("Form", 12), ("Payer / Employer", 30), ("Identifier", 30),
              ("Key Amount", 15), ("What needs resolving", 78)])
    flagged = [r for r in recs if r["flags"]]
    row = 2
    for r in flagged:
        ident = r.get("description") or r["values"].get("property_description") \
            or r["values"].get("account_number") or r["values"].get("distribution_codes") or ""
        amt = None
        for k in ("proceeds", "wages", "gross_distribution", "gross_amount", "interest",
                  "ordinary_dividends", "nonemployee_compensation", "other_income",
                  "debt_discharged", "gross_proceeds", "unemployment", "state_tax_refund",
                  "allocated_tips", "net_benefits", "gross_winnings"):
            if r["values"].get(k) is not None:
                amt = r["values"][k]
                break
        for j, v in enumerate([r["form"], r["payer_name"], str(ident), amt,
                               "; ".join(r["flags"])], 1):
            _put(ws, row, j, v)
        ws.cell(row=row, column=4).number_format = MONEY
        ws.cell(row=row, column=5).alignment = Alignment(wrap_text=True, vertical="top")
        ws.cell(row=row, column=5).fill = FLAG_FILL
        row += 1
    if not flagged:
        ws.cell(row=2, column=1, value="No exceptions identified.").font = BASE
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:E{max(row - 1, 2)}"


# ------------------------------------------------------------ unmapped fields

def _unmapped(ws, parsed) -> None:
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 60
    ws.column_dimensions["B"].width = 12
    ws.column_dimensions["C"].width = 70
    ws["A1"] = "Labels captured but not mapped"
    ws["A1"].font = TITLE
    ws["A2"] = ("These labels were read off the transcript but are not in field_map.yaml, so they "
                "feed no total. Do not send this workbook. Send the exception report instead; it "
                "lists these labels with no client data. Send it to "
                f"{_S['maintainer']}.")
    ws["A2"].font = SMALL
    row = 4
    for col, name in ((1, "Form and label as printed"), (2, "Occurrences"), (3, "Action")):
        c = ws.cell(row=row, column=col, value=name)
        c.font, c.fill = HDR_FONT, HDR_FILL
    row += 1
    for label, count in parsed["unmapped_labels"] or [("None. Every label mapped.", "")]:
        ws.cell(row=row, column=1, value=label).font = BASE
        ws.cell(row=row, column=2, value=count).font = BASE
        ws.cell(row=row, column=3, value="Add to reference/field_map.yaml if it belongs in a total."
                if count != "" else "").font = BASE
        row += 1

    row += 2
    ws.cell(row=row, column=1, value="Form types with no field map").font = BOLD
    row += 1
    for desig, count in parsed.get("unknown_forms") or [("None.", "")]:
        ws.cell(row=row, column=1, value=desig).font = BASE
        ws.cell(row=row, column=2, value=count).font = BASE
        ws.cell(row=row, column=3, value="Add a forms entry in field_map.yaml. Records were "
                "captured but no field feeds a total." if count != "" else "").font = BASE
        row += 1


# ---------------------------------------------------------------- source log

def _source_log(ws, parsed, b_recs, others, all_end, form_sheets, types, det_end=2,
                ut_names=()) -> None:
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 44
    ws.column_dimensions["B"].width = 30
    ws.column_dimensions["C"].width = 18
    ws.column_dimensions["D"].width = 18
    ws.column_dimensions["E"].width = 20
    ws["A1"] = "Source Log"
    ws["A1"].font = TITLE

    h = parsed["header"]
    rows = [
        ("Source file", h.get("source_file")),
        ("Transcript type", h.get("transcript_type") or "not stated"),
        ("Tax period requested", h.get("tax_period") or "not stated"),
        ("Transcript request date", h.get("request_date") or "not stated"),
        ("Taxpayer ID, last four only", h.get("ssn_last4") or "not captured"),
        ("Parsed at", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        ("Tool version", app_version()),
        ("Ran from", str(install_root())),
        ("Information returns parsed, total", len(parsed["records"])),
        ("Form 1099-B and 1099-DA transactions", len(b_recs)),
        ("Other information returns", len(others)),
        ("Originals replaced by a corrected form, not in totals", len(parsed.get("superseded") or [])),
        ("Records flagged for review", len([r for r in parsed["records"] if r["flags"]])),
        ("Distinct payers", len({r["payer_tin"] or r["payer_name"] for r in parsed["records"]})),
        ("Rows on All Fields sheet", all_end - 1),
    ]
    audit = parsed.get("dollar_audit")
    if audit:
        rows += [
            ("Dollar amounts printed, not counting zeros", audit["printed"]),
            ("  read into a box", audit["placed"]),
            ("  set aside and flagged, not in any total", audit["set_aside"]),
            ("  NOT ACCOUNTED FOR, see warnings below", len(audit["missing"])),
        ]
    r = 3
    for k, v in rows:
        ws.cell(row=r, column=1, value=_safe(k)).font = BOLD
        _put(ws, r, 2, v)
        r += 1

    r += 1
    ws.cell(row=r, column=1, value="Forms present on this transcript").font = BOLD
    r += 1
    counts: dict[str, int] = {}
    for rec in parsed["records"]:
        counts[rec["form"]] = counts.get(rec["form"], 0) + 1
    for desig, n in sorted(counts.items()):
        ws.cell(row=r, column=1, value=desig).font = BASE
        ws.cell(row=r, column=2, value=f"{n} record(s)").font = BASE
        r += 1

    r += 1
    ws.cell(row=r, column=1, value="Tie checks, per-form sheet total vs All Fields").font = BOLD
    r += 1
    for col, name in ((1, "Form"), (2, "Field"), (3, "Form sheet"), (4, "All Fields"), (5, "Result")):
        c = ws.cell(row=r, column=col, value=name)
        c.font, c.fill = HDR_FONT, HDR_FILL
    r += 1
    A = "'All Fields'"
    for desig, (_name, totals) in sorted(form_sheets.items()):
        for field, cell in sorted(totals.items()):
            ws.cell(row=r, column=1, value=desig).font = BASE
            ws.cell(row=r, column=2, value=field).font = BASE
            c = ws.cell(row=r, column=3, value=f"={cell}")
            c.font, c.number_format = BASE, MONEY
            c = ws.cell(row=r, column=4,
                        value=f'=SUMIFS({A}!$F$2:$F${all_end},{A}!$A$2:$A${all_end},"{desig}",'
                              f'{A}!$D$2:$D${all_end},"{field}")')
            c.font, c.number_format = BASE, MONEY
            ws.cell(row=r, column=5,
                    value=f'=IF(ROUND(C{r}-D{r},2)=0,"ties","INVESTIGATE")').font = BASE
            r += 1
    if not form_sheets:
        ws.cell(row=r, column=1, value="No non-1099-B forms to tie.").font = BASE
        r += 1

    if ut_names:
        r += 1
        ws.cell(row=r, column=1, value="UltraTax import sheets").font = BOLD
        r += 1
        _put(ws, r, 1, "Sheets starting UT hold one broker each, laid out for UltraTax CS "
                       "(Income > B&D, Schedule for detail, Import Spreadsheet). Map columns 1-10 "
                       "once and save the mapping. Never map the 'do not map' columns.")
        r += 1
        refs = ",".join(f"'{n}'!E2:E5000" for n in ut_names)
        _put(ws, r, 1, "Proceeds on UltraTax sheets vs 8949 Detail")
        c = ws.cell(row=r, column=3, value=f"=SUM({refs})")
        c.font, c.number_format = BASE, MONEY
        c = ws.cell(row=r, column=4, value=f"=SUM('8949 Detail'!$J$2:$J${det_end})")
        c.font, c.number_format = BASE, MONEY
        ws.cell(row=r, column=5, value=f'=IF(ROUND(C{r}-D{r},2)=0,"ties","INVESTIGATE")').font = BASE
        r += 1

    r += 1
    ws.cell(row=r, column=1, value="Labels matched approximately (confirm these)").font = BOLD
    r += 1
    for lbl, how in parsed.get("approx_matches") or [("None.", "")]:
        _put(ws, r, 1, lbl)
        _put(ws, r, 2, how)
        r += 1

    r += 1
    ws.cell(row=r, column=1, value="Extraction warnings").font = BOLD
    r += 1
    for w in parsed["warnings"] or ["None."]:
        _put(ws, r, 1, w)
        r += 1
