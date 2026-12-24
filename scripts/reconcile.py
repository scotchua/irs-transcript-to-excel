"""
Return Match: compare what the IRS has on file (Wage & Income transcript) with
what the filed return reported (Tax Return Transcript), using the checks in
reference/reconciliation.yaml.

The comparison is computed here in Python for the run summary and the firm
roll-up, and written into the workbook as Excel formulas over the All Fields and
Return Transcript sheets, so a reviewer can trace and correct every number.
The two must agree; tests/run_tests.py checks that they do.
"""

from __future__ import annotations

import yaml

try:
    from resources import resource_path, settings
    from return_parse import is_joint
except ImportError:
    from .resources import resource_path, settings
    from .return_parse import is_joint

RULES_PATH = resource_path("reference", "reconciliation.yaml")

STATUS_MATCH = "Match"
STATUS_NONE = "No activity"
STATUS_NOT_FOUND = "Not found on return transcript"
STATUS_COVERED = "Covered by the rows above"
STATUS_SHARED_SHORT = "SHORT: forms share this line"
STATUS_SEE_COMBINED = "Shared line is short, see combined row"
STATUS_ONLY_DISTRIBUTIONS = "MISSING: return shows only fund distributions"


def load_rules() -> list[dict]:
    checks = yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))["checks"]
    for c in checks:   # YAML reads bare 1098 or 5498 as numbers
        c["irs"] = [[str(f), str(k)] for f, k in c["irs"]]
    return checks


def irs_total(records: list[dict], pairs: list) -> tuple[float, int]:
    total, n = 0.0, 0
    for r in records:
        for form, field in pairs:
            if form != "__ANY__" and r["form"] != form:
                continue
            v = r["values"].get(field)
            if isinstance(v, float):
                total += v
                if v:
                    n += 1
    return round(total, 2), n


def _ret_total(ret: dict, keys: list) -> float | None:
    hits = [ret["values"][k] for k in keys if k in ret["found"]]
    return round(sum(hits), 2) if hits else None


def status_for(risk: str, irs: float, ret: float | None, tol: float) -> str:
    """Single source of truth for the status text. Mirrored by an Excel formula."""
    if risk == "presence":
        if irs <= tol:
            return STATUS_NONE
        if ret is None:
            return STATUS_NOT_FOUND
        return "MISSING: IRS shows sales, return shows none" if abs(ret) <= tol else "Present"
    if ret is None:
        return STATUS_NONE if abs(irs) <= tol else STATUS_NOT_FOUND
    diff = ret - irs
    if abs(diff) <= tol:
        return STATUS_MATCH
    if risk == "return_lower":
        if irs <= tol and diff < 0:
            return STATUS_NONE          # a loss on the line, and no IRS form that belongs there
        return "SHORT: IRS has more" if diff < 0 else "Return higher (usually fine)"
    if risk == "return_higher":
        return "OVER: return claims more" if diff > 0 else "Return lower (usually fine)"
    return "OVER: return claims more" if diff > 0 else "SHORT: return claims less"


def combined_status(irs: float, ret: float | None, uncovered: float, tol: float) -> str:
    """Status of a combined row. uncovered = the shortfall its member rows do not already show."""
    if irs <= tol:
        return STATUS_NONE
    if ret is None:
        return STATUS_NOT_FOUND if uncovered > tol else STATUS_COVERED
    if uncovered > tol:
        return STATUS_SHARED_SHORT
    if abs(ret - irs) <= tol:
        return STATUS_MATCH
    return "Return higher (usually fine)" if ret > irs else STATUS_COVERED


def _shared_lines(rows: list[dict], tol: float) -> None:
    """Second pass, for checks that share a return line. Mirrored by Excel formulas."""
    by_id = {r["id"]: r for r in rows}
    for r in rows:
        irs, ret = r["irs_value"], r["ret_value"]
        r["shortfall"] = 0.0 if ret is None else round(max(0.0, min(irs, irs - ret)), 2)
        # shown = the part of this row's IRS amount its own status already reports as missing.
        # Never more than the IRS amount, or a loss on the return would hide other rows' gaps.
        gap = irs if ret is None else min(irs, irs - ret)
        if r["risk"] == "combined":
            r["shown"] = 0.0 if irs <= tol else round(max(0.0, gap - sum(by_id[m]["shown"]
                                                                          for m in r["members"])), 2)
            r["shortfall"] = 0.0 if ret is None else r["shown"]
            r["status"] = combined_status(irs, ret, r["shown"], tol)
        else:
            r["shown"] = round(gap, 2) if irs > tol and gap > tol else 0.0
        dist = by_id.get(r.get("distributions"))
        if dist and r["status"] == "Present" and dist["irs_value"] > tol \
                and abs(r["ret_value"] - dist["irs_value"]) <= tol:
            r["status"] = STATUS_ONLY_DISTRIBUTIONS
    for c in rows:
        if c["risk"] == "combined" and c["status"] == STATUS_SHARED_SHORT:
            for m in c["members"]:
                r = by_id[m]
                if r["risk"] != "combined" and r["irs_value"] > tol and r["status"] in (STATUS_MATCH, "Return higher (usually fine)"):
                    r["status"] = STATUS_SEE_COMBINED


def is_problem(status: str) -> bool:
    return status.startswith(("SHORT", "OVER", "MISSING"))


def reconcile(wi: dict, ret: dict) -> dict:
    """wi: merged W&I parse. ret: parse_return output. Returns rows, warnings, summary."""
    tol = float(settings().get("reconciliation_tolerance", 10.0))
    warnings: list[str] = []
    wi_year = _year(wi["header"].get("tax_period"))
    rt_year = ret["header"].get("year")
    if wi_year and rt_year and wi_year != rt_year:
        warnings.append(f"Tax years differ: W&I transcript is {wi_year}, return transcript is "
                        f"{rt_year}. No comparison was made.")
        return {"rows": [], "warnings": warnings, "tolerance": tol, "compared": False,
                "header": ret["header"], "summary": _summary([]), "ret_rows": ret["rows"]}

    wi_ssns = {s for s in (wi.get("ssn_last4s") or [wi["header"].get("ssn_last4")]) if s}
    tp, sp = ret["header"].get("ssn_last4"), ret["header"].get("spouse_last4")
    joint = is_joint(ret["header"].get("filing_status")) or bool(sp)
    if tp and wi_ssns and tp not in wi_ssns and (not sp or sp not in wi_ssns):
        warnings.append(f"The return transcript is for SSN ending {tp}, but the W&I transcript(s) are "
                        f"for {', '.join(sorted(wi_ssns))}. These may be different taxpayers.")
    if joint and sp and sp not in wi_ssns:
        warnings.append(f"Joint return, but there is no W&I transcript for the spouse (SSN ending {sp}). "
                        "The IRS column covers only the taxpayer, so shortfalls are understated and a "
                        "higher return figure is expected. Add the spouse's W&I transcript.")
    elif joint and not sp and len(wi_ssns) < 2:
        warnings.append("Joint return. If the spouse had income, add the spouse's W&I transcript; "
                        "otherwise the IRS column is incomplete.")

    rows = []
    for chk in load_rules():
        irs, n_docs = irs_total(wi["records"], chk["irs"])
        r1 = _ret_total(ret, chk["ret"])
        r2 = _ret_total(ret, chk.get("ret_alt") or [])
        ret_val = r1 if r2 is None else (r2 if r1 is None else max(r1, r2))
        st = "" if chk["risk"] == "combined" else status_for(chk["risk"], irs, ret_val, tol)
        labels = [ret["found"][k] for k in chk["ret"] + (chk.get("ret_alt") or []) if k in ret["found"]]
        rows.append({**chk, "irs_value": irs, "irs_docs": n_docs, "ret_value": ret_val,
                     "ret_labels": labels, "status": st,
                     "difference": None if ret_val is None else round(ret_val - irs, 2)})
    _shared_lines(rows, tol)
    return {"rows": rows, "warnings": warnings, "tolerance": tol, "compared": True,
            "header": ret["header"], "summary": _summary(rows), "ret_rows": ret["rows"]}


def _summary(rows: list[dict]) -> dict:
    probs = [r for r in rows if is_problem(r["status"])]
    short_amt = sum(r["shortfall"] for r in probs
                    if r["status"].startswith("SHORT") and r["difference"] is not None
                    and r["risk"] in ("return_lower", "either", "combined"))
    wh = next((r for r in rows if r["id"] == "fed_withholding"), None)
    short_high = sum(r["shortfall"] for r in probs
                     if r["status"].startswith("SHORT") and r["difference"] is not None
                     and r["risk"] in ("return_lower", "either", "combined") and r.get("severity") == "high")
    return {
        "short_total_high": round(short_high, 2),
        "problems": len(probs),
        "high": sum(1 for r in probs if r.get("severity") == "high"),
        "short_total": round(short_amt, 2),
        "not_found": sum(1 for r in rows if r["status"] == STATUS_NOT_FOUND),
        "withholding_status": wh["status"] if wh else "",
        "problem_ids": [r["id"] for r in probs],
    }


def _year(text):
    import re
    m = re.search(r"(19|20)\d\d", str(text or ""))
    return m.group(0) if m else None
