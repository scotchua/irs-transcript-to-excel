"""
Return Match and Return Transcript sheets.

Return Transcript: every dollar line read from the return transcript, with the
key it maps to. Return Match: one row per check. The IRS column sums the All
Fields sheet, the Return column sums the Return Transcript sheet, and the status
is an Excel formula, so every figure traces to a line and recalculates when a
reviewer corrects one.
"""

from __future__ import annotations

from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

RED = PatternFill("solid", fgColor="F8D7DA")
YELLOW = PatternFill("solid", fgColor="FFF3CD")
BANNER_FONT = Font(name="Arial", size=10, bold=True, color="C00000")
BANNER_FILL = PatternFill("solid", fgColor="FDE9E7")


def _irs_formula(pairs, all_end, count=False):
    A = "'All Fields'"
    parts = []
    for form, field in pairs:
        if form == "__ANY__":
            parts.append(f'COUNTIFS({A}!$D$2:$D${all_end},"{field}",{A}!$F$2:$F${all_end},"<>0")'
                         if count else
                         f'SUMIF({A}!$D$2:$D${all_end},"{field}",{A}!$F$2:$F${all_end})')
        else:
            parts.append(f'COUNTIFS({A}!$A$2:$A${all_end},"{form}",{A}!$D$2:$D${all_end},"{field}",'
                         f'{A}!$F$2:$F${all_end},"<>0")' if count else
                         f'SUMIFS({A}!$F$2:$F${all_end},{A}!$A$2:$A${all_end},"{form}",'
                         f'{A}!$D$2:$D${all_end},"{field}")')
    return "=" + "+".join(parts)


def _ret_parts(keys, rt_end):
    R = "'Return Transcript'"
    found = "+".join(f'COUNTIF({R}!$D$2:$D${rt_end},"{k}")' for k in keys) or "0"
    total = "+".join(f'SUMIF({R}!$D$2:$D${rt_end},"{k}",{R}!$E$2:$E${rt_end})' for k in keys) or "0"
    return f"({found})>0", f"({total})"


def _ret_formula(chk, rt_end):
    f1, t1 = _ret_parts(chk["ret"], rt_end)
    alt = chk.get("ret_alt") or []
    if not alt:
        return f'=IF({f1},{t1},"")'
    f2, t2 = _ret_parts(alt, rt_end)
    return f'=IF({f2},IF({f1},MAX({t1},{t2}),{t2}),IF({f1},{t1},""))'


def _status_formula(risk, r, tol="$B$6"):
    C, E = f"C{r}", f"E{r}"
    if risk == "presence":
        return (f'=IF({C}<={tol},"No activity",IF({E}="","Not found on return transcript",'
                f'IF(ABS({E})<={tol},"MISSING: IRS shows sales, return shows none","Present")))')
    if risk == "return_lower":
        both = '"SHORT: IRS has more","Return higher (usually fine)"'
        test = f"{E}-{C}<0"
        return (f'=IF({E}="",IF(ABS({C})<={tol},"No activity","Not found on return transcript"),'
                f'IF(ABS({E}-{C})<={tol},"Match",IF(AND({C}<={tol},{test}),"No activity",'
                f'IF({test},{both}))))')
    elif risk == "return_higher":
        both = '"OVER: return claims more","Return lower (usually fine)"'
        test = f"{E}-{C}>0"
    else:
        both = '"OVER: return claims more","SHORT: return claims less"'
        test = f"{E}-{C}>0"
    return (f'=IF({E}="",IF(ABS({C})<={tol},"No activity","Not found on return transcript"),'
            f'IF(ABS({E}-{C})<={tol},"Match",IF({test},{both})))')


def _shortfall_formula(chk, r, row_of, short):
    """Hidden helper column, "shown" in reconcile._shared_lines: the part of the IRS amount this
    row already reports as missing, and for a combined row only what its members do not."""
    tol, gap = "$B$6", f'IF(E{r}="",C{r},MIN(C{r},C{r}-E{r}))'
    if chk["risk"] != "combined":
        return f'=IF(C{r}<={tol},0,IF({gap}>{tol},{gap},0))'
    members = "+".join(f"{short}{row_of[m]}" for m in chk["members"])
    return f'=IF(C{r}<={tol},0,MAX(0,ROUND({gap}-({members}),2)))'


def _full_status(chk, r, row_of, short, rows, tol="$B$6"):
    """The status formula, plus the rules for checks that share a return line. Mirrors
    reconcile._shared_lines."""
    if chk["risk"] == "combined":
        return (f'=IF(C{r}<={tol},"No activity",IF(E{r}="",IF({short}{r}>{tol},'
                f'"Not found on return transcript","Covered by the rows above"),'
                f'IF({short}{r}>{tol},"SHORT: forms share this line",IF(ABS(E{r}-C{r})<={tol},"Match",'
                f'IF(E{r}>C{r},"Return higher (usually fine)","Covered by the rows above")))))')
    base = _status_formula(chk["risk"], r)
    if chk.get("distributions"):
        d = f"C{row_of[chk['distributions']]}"
        return base.replace('"Present"', f'IF({d}>{tol},IF(ABS(E{r}-{d})<={tol},'
                            f'"MISSING: return shows only fund distributions","Present"),"Present")')
    combined = [row_of[c["id"]] for c in rows if c["risk"] == "combined" and chk["id"] in c["members"]]
    if not combined:
        return base
    short_any = ",".join(f'LEFT(G{c},5)="SHORT"' for c in combined)
    b = base[1:]
    return (f'=IF(AND(C{r}>{tol},OR({b}="Match",{b}="Return higher (usually fine)"),OR({short_any})),'
            f'"Shared line is short, see combined row",{b})')


def add_return_sheets(wb, recon, all_end, put, hdr_font, hdr_fill, title, small, bold, money):
    # ---- Return Transcript: every dollar line, traceable
    rt = wb.create_sheet("Return Transcript")
    rt.sheet_view.showGridLines = False
    cols = [("Section", 40), ("Occurrence", 11), ("Label as printed", 58), ("Key used by Return Match", 26),
            ("Amount", 16)]
    for i, (n, w) in enumerate(cols, 1):
        c = rt.cell(row=1, column=i, value=n)
        c.font, c.fill = hdr_font, hdr_fill
        rt.column_dimensions[get_column_letter(i)].width = w
    row = 2
    for line in recon["ret_rows"]:
        put(rt, row, 1, line["section"])
        put(rt, row, 2, line["occurrence"])
        put(rt, row, 3, line["label"])
        put(rt, row, 4, line["key"] or "")
        c = put(rt, row, 5, line["amount"])
        c.number_format = money
        row += 1
    rt_end = max(row - 1, 2)
    rt.freeze_panes = "A2"
    rt.auto_filter.ref = f"A1:E{rt_end}"

    # ---- Return Match
    ws = wb.create_sheet("Return Match")
    ws.sheet_view.showGridLines = False
    widths = [44, 9, 16, 7, 16, 16, 34, 46, 70, 30]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    h = recon["header"]
    ws["A1"] = "Return Match: what the IRS has vs what the return reported"
    ws["A1"].font = title
    ws["A2"] = (f"Return transcript: {h.get('source_file')}, tax year {h.get('year') or 'not stated'}, "
                f"filing status {h.get('filing_status') or 'not stated'}, received "
                f"{h.get('received_date') or 'not stated'}.")
    ws["A2"].font = small
    ws["A3"] = ("Draft for licensed review. These checks mirror how the IRS matches information returns "
                "to filed returns; the IRS's own rules and tolerances are not public. A flag means look, "
                "not that the return is wrong.")
    ws["A3"].font = Font(name="Arial", size=9, italic=True, color="595959")
    if recon["warnings"]:
        ws["A4"] = "CHECK FIRST: " + " ".join(recon["warnings"])
        ws["A4"].font, ws["A4"].fill = BANNER_FONT, BANNER_FILL
        ws["A4"].alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[4].height = 45
    ws["A6"], ws["B6"] = "Tolerance ($, firm setting)", recon["tolerance"]
    ws["A6"].font, ws["B6"].font = bold, bold
    ws["B6"].number_format = money

    hdr = ["Check", "Severity", "IRS has (W&I)", "Docs", "Return shows", "Difference (return - IRS)",
           "Status", "Return line(s) used", "Why the figures can differ", "Reviewer note"]
    H = 8
    for i, n in enumerate(hdr, 1):
        c = ws.cell(row=H, column=i, value=n)
        c.font, c.fill = hdr_font, hdr_fill
        c.alignment = Alignment(wrap_text=True, vertical="center")
    ws.row_dimensions[H].height = 30

    if not recon["compared"]:
        ws.cell(row=H + 1, column=1, value="No comparison made. See the warning above.").font = bold
        return ["Return Match", "Return Transcript"]

    row = H + 1
    first = row
    row_of = {c["id"]: first + i for i, c in enumerate(recon["rows"])}
    SHORT = "K"
    ws.column_dimensions[SHORT].hidden = True
    ws.cell(row=H, column=11, value="Already reported as missing (helper)")
    for chk in recon["rows"]:
        put(ws, row, 1, chk["label"])
        put(ws, row, 2, "High" if chk.get("severity") == "high" else "Review")
        c = ws.cell(row=row, column=3, value=_irs_formula(chk["irs"], all_end))
        c.number_format = money
        c = ws.cell(row=row, column=4, value=_irs_formula(chk["irs"], all_end, count=True))
        c.number_format = "0"
        c = ws.cell(row=row, column=5, value=_ret_formula(chk, rt_end))
        c.number_format = money
        c = ws.cell(row=row, column=6, value=f'=IF(E{row}="","",E{row}-C{row})')
        c.number_format = money
        ws.cell(row=row, column=7, value=_full_status(chk, row, row_of, SHORT, recon["rows"]))
        ws.cell(row=row, column=11, value=_shortfall_formula(chk, row, row_of, SHORT)).number_format = money
        put(ws, row, 8, "; ".join(chk["ret_labels"]) or "(none found)")
        c = put(ws, row, 9, chk.get("why", ""))
        c.alignment = Alignment(wrap_text=True, vertical="top")
        for col in range(1, 11):
            ws.cell(row=row, column=col).alignment = Alignment(wrap_text=True, vertical="top")
        row += 1
    last = row - 1

    ws["A5"] = (f'=COUNTIF(G{first}:G{last},"SHORT*")+COUNTIF(G{first}:G{last},"OVER*")'
                f'+COUNTIF(G{first}:G{last},"MISSING*")&" item(s) need a look, "'
                f'&COUNTIFS(B{first}:B{last},"High",G{first}:G{last},"SHORT*")'
                f'+COUNTIFS(B{first}:B{last},"High",G{first}:G{last},"OVER*")'
                f'+COUNTIFS(B{first}:B{last},"High",G{first}:G{last},"MISSING*")&" of them high severity. "'
                f'&COUNTIF(G{first}:G{last},"Not found*")&" could not be compared."')
    ws["A5"].font = bold

    rng = f"A{first}:J{last}"
    for prefix in ("SHORT", "OVER", "MISSING"):
        ws.conditional_formatting.add(rng, FormulaRule(
            formula=[f'LEFT($G{first},{len(prefix)})="{prefix}"'], fill=RED, stopIfTrue=True))
    ws.conditional_formatting.add(rng, FormulaRule(
        formula=[f'OR($G{first}="Not found on return transcript",LEFT($G{first},11)="Shared line")'],
        fill=YELLOW, stopIfTrue=True))
    ws.freeze_panes = f"B{first}"
    return ["Return Match", "Return Transcript"]
