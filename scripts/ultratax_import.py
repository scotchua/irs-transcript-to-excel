"""
UltraTax CS import sheets for 1099-B and 1099-DA detail.

UltraTax CS can import a spreadsheet into any statement dialog, using a column
mapping that is saved once and reused. Sales go on the Income > B&D screen,
"Schedule for detail" statement, one B&D screen per broker. So this module
writes one sheet per broker, each laid out for that import:

  - row 1 holds the headings, data starts on row 2
  - no title rows, totals, merged cells, or formulas
  - values only, so the import reads exactly what is shown

Column meanings follow Thomson Reuters' published field list for the B&D
detail statement: 8949 Box code (1 = basis reported, Box A or D; 2 = basis not
reported, Box B or E; 3 = not on a 1099-B, Box C or F), Description, Date
Acq'd, Date Sold, Sales Price, Cost/Basis, Adj Code, Adj to G/L, the term
override (1 = short-term, 2 = long-term), and Fed W/H.

What is deliberately left out, with a note on the row instead:
  - accrued market discount (code D): its treatment needs a judgment call
  - loss not allowed (code L): the adjustment amount is not on the transcript
  - the 8949 Box for digital assets: UltraTax's code for the 2025 boxes G-L
    has not been verified, so 1099-DA sheets leave the box blank
Helper columns after "Fed W/H" (Review note, Broker, CUSIP) are for people and
should not be mapped.
"""

from __future__ import annotations

import re
from datetime import date

from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

BOX_CODE = {"A": 1, "D": 1, "B": 2, "E": 2, "C": 3, "F": 3}
TERM_CODE = {"ST": 1, "LT": 2}

COLUMNS = [
    ("8949 Box", 9), ("Description", 34), ("Date Acq'd", 12), ("Date Sold", 12),
    ("Sales Price", 14), ("Cost/Basis", 14), ("Adj Code", 9), ("Adj to G/L", 13),
    ("Force", 8), ("Fed W/H", 12),
    ("Review note (do not map)", 70), ("Broker (do not map)", 30), ("CUSIP (do not map)", 13),
]
N_IMPORT_COLS = 10          # columns 1-10 are the import; 11+ are helpers

NUM = "#,##0.00"
DATEFMT = "mm/dd/yyyy"


def _sheet_name(prefix: str, n: int, broker: str, taken: set) -> str:
    short = re.sub(r"[\[\]:*?/\\']", "", broker or "Broker").strip()
    base = f"{prefix} {n} {short}"[:31].rstrip()
    name, k = base, 2
    while name in taken:
        name = f"{base[:28]} {k}"
        k += 1
    taken.add(name)
    return name


def _row_values(r: dict, digital: bool):
    notes = []
    box = None if digital else BOX_CODE.get(r.get("box_8949"))
    if digital:
        notes.append("Digital asset: set the 2025 digital-asset 8949 box (G-L) in UltraTax; "
                     f"transcript box {r.get('box_8949')}")
    elif box is None:
        notes.append("8949 box could not be determined; set it before importing")

    desc = (r.get("description") or "").strip()
    if not desc:
        desc = f"CUSIP {r['cusip']}" if r.get("cusip") else "Sale (no description on transcript)"
        notes.append("No description on the transcript")

    da, ds = r.get("date_acquired"), r.get("date_sold")
    acq = da if isinstance(da, date) else ("VARIOUS" if da == "VARIOUS" else None)
    sold = ds if isinstance(ds, date) else None
    if da == "NOT PROVIDED" or da is None:
        notes.append("Date acquired not on transcript; Force column sets the term")
    if sold is None:
        notes.append("Date sold missing")

    term = TERM_CODE.get(r.get("term"))
    if term is None:
        notes.append("Term unknown; set Force before importing")

    basis = r.get("cost_basis")
    if basis is None:
        notes.append("Basis not reported; enter it from taxpayer records")

    adj_code, adj_amt = None, None
    wash = r.get("wash_sale") or 0
    if wash:
        adj_code, adj_amt = "W", round(wash, 2)
    if r.get("accrued_market_discount"):
        notes.append(f"Accrued market discount {r['accrued_market_discount']:,.2f} not entered "
                     "(code D needs review)")
    if str((r.get("values") or {}).get("loss_not_allowed", "")).strip().lower() not in (
            "", "box not checked", "nothing checked", "not checked", "no"):
        notes.append("Loss not allowed box is set (code L); enter the adjustment by hand")
    vals = r.get("values") or {}
    if vals.get("aggregate_profit") or vals.get("profit_closed_contracts"):
        notes.append("Section 1256 amounts belong on Form 6781, not this screen")

    fed = r.get("fed_withheld") or None
    return [box, desc, acq, sold, r.get("proceeds"), basis, adj_code, adj_amt, term, fed,
            "; ".join(notes), r.get("payer_name", ""), r.get("cusip", "")]


def add_ultratax_sheets(wb, b_recs: list, put, hdr_font, hdr_fill) -> list[str]:
    """Add one import sheet per broker. Returns the sheet names, in order."""
    if not b_recs:
        return []
    groups: dict[tuple, list] = {}
    display: dict[tuple, str] = {}
    for r in b_recs:
        digital = r["form"] == "1099-DA"
        # Same broker identity the Capital Gains sheet uses: the TIN when it is clean,
        # TIN plus name when it is masked, so name variants of one broker stay together.
        party = str(r.get("group_key", "")).split("|")[0] or r.get("payer_name", "")
        key = (digital, party)
        groups.setdefault(key, []).append(r)
        display.setdefault(key, r.get("payer_name", ""))

    taken = set(wb.sheetnames)
    names = []
    note_fill = PatternFill("solid", fgColor="FFF3CD")
    for i, (key, recs) in enumerate(
            sorted(groups.items(), key=lambda kv: (kv[0][0], str(display[kv[0]]))), 1):
        digital = key[0]
        name = _sheet_name("UT-DA" if digital else "UT", i, display[key], taken)
        ws = wb.create_sheet(name)
        names.append(name)
        for c, (head, width) in enumerate(COLUMNS, 1):
            cell = ws.cell(row=1, column=c, value=head)
            cell.font = hdr_font if c <= N_IMPORT_COLS else Font(name="Arial", size=10, bold=True,
                                                                     italic=True, color="595959")
            if c <= N_IMPORT_COLS:
                cell.fill = hdr_fill
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            ws.column_dimensions[get_column_letter(c)].width = width
        for rn, r in enumerate(recs, 2):
            vals = _row_values(r, digital)
            for c, v in enumerate(vals, 1):
                cell = put(ws, rn, c, v)
                if c in (5, 6, 8, 10) and isinstance(v, (int, float)):
                    cell.number_format = NUM
                if c in (3, 4) and isinstance(v, date):
                    cell.number_format = DATEFMT
            if vals[10]:
                ws.cell(row=rn, column=11).fill = note_fill
        ws.freeze_panes = "A2"
    return names
