"""
Shared processing used by the single run (run_transcript.py) and the batch run
(batch_run.py): sort files by transcript type, merge Wage & Income transcripts,
pair a return transcript of the same tax year, build the workbook, and write the
exception report when there is anything to look at.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from datetime import date
from pathlib import Path

try:
    from mapping_report import needs_report, not_recognized, share_report, write_report
    from reconcile import reconcile
    from resources import app_version, report_folder, settings
    from return_parse import parse_return, sniff
    from transcript_excel import build
    from transcript_parse import note, parse
except ImportError:
    from .mapping_report import needs_report, not_recognized, share_report, write_report
    from .reconcile import reconcile
    from .resources import app_version, report_folder, settings
    from .return_parse import parse_return, sniff
    from .transcript_excel import build
    from .transcript_parse import note, parse

TRANSCRIPT_SUFFIXES = {".pdf", ".txt"}
NOT_SUPPORTED = {
    "account": "Account transcript: not supported yet (it holds balances and payments, not income).",
    "unknown": "Not recognized as an IRS transcript.",
}


def classify(files: list[Path]) -> dict:
    """Split files into W&I transcripts, return transcripts, and skipped files."""
    out = {"wi": [], "returns": [], "skipped": []}
    for f in files:
        try:
            info = sniff(f)
        except Exception as e:  # unreadable PDF
            out["skipped"].append((f, f"Could not read: {type(e).__name__}"))
            continue
        if info["type"] == "wage_income":
            out["wi"].append(info)
        elif info["type"] in ("return", "record_of_account"):
            out["returns"].append(info)
        else:
            out["skipped"].append((f, NOT_SUPPORTED.get(info["type"], "Skipped.")))
    return out


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _signature(rec: dict) -> tuple:
    """Everything read from one information return, to recognize the same one again."""
    return (rec["form"], rec["payer_tin"],
            tuple(sorted((k, str(v)) for k, v in rec["values"].items())),
            tuple(sorted((k, str(v)) for k, v in rec["unmapped_money"] + rec["unreadable_money"])))


CORRECTION = re.compile(r"correct|amend", re.I)


def _same_form_key(rec: dict) -> tuple:
    """What an original and its correction have in common. Sales also need the same security
    and sale date, because one broker account holds many."""
    v = rec["values"]
    key = (rec.get("_who"), rec["form"], rec["payer_tin"], rec["payer_name"].upper(),
           str(v.get("account_number") or ""), str(v.get("entity_type") or ""))
    if rec["form"] in ("1099-B", "1099-DA"):
        key += tuple(str(v.get(k) or "").upper() for k in
                     ("cusip", "description", "date_acquired", "date_sold", "quantity"))
    return key


def split_superseded(records: list[dict]) -> tuple[list[dict], list[dict], list[str]]:
    """Take the original out of the totals when exactly one correction clearly replaces it.

    Anything less certain stays in the totals and is named in a warning. A corrected W-2 is
    always left for a person: a W-2c may show only what changed.
    """
    groups: dict[tuple, list[dict]] = {}
    for r in records:
        groups.setdefault(_same_form_key(r), []).append(r)
    drop: dict[int, str] = {}
    warnings: list[str] = []
    replaced: list[str] = []
    for grp in groups.values():
        fixed = [r for r in grp if CORRECTION.search(str(r["values"].get("submission_type", "")))]
        orig = [r for r in grp if not any(r is f for f in fixed)]
        if not fixed:
            continue
        name = f"{grp[0]['form']} from {grp[0]['payer_name']}"
        v = grp[0]["values"]
        # One payer can file several of the same form, so something must identify this one.
        known = v.get("account_number")
        if grp[0]["form"] in ("1099-B", "1099-DA"):
            known = known and isinstance(v.get("date_sold"), date) and (v.get("cusip") or v.get("description"))
        clear = len(fixed) == 1 and len(orig) == 1 and grp[0]["payer_tin"] and known
        if orig and clear and grp[0]["form"] != "W-2":
            for r in orig:
                drop[id(r)] = name
            fixed[0]["flags"].append(note(
                "Replaces an earlier original, which is left out of the totals and listed on Exceptions. "
                "Confirm."))
            replaced.append(name)
        elif orig:
            for r in orig:
                r["flags"].append(note(
                    "A corrected form from the same payer is also in the totals. Decide which one counts."))
            warnings.append(f"{name}: an original and a corrected form are BOTH in the totals, because it "
                            "is not certain which one replaces which. Decide on the Exceptions sheet.")
        else:
            if len(fixed) > 1:
                for r in fixed:
                    r["flags"].append(note(
                        "More than one corrected form from this payer is in the totals. Decide which one "
                        "counts."))
                warnings.append(f"{name}: {len(fixed)} corrected forms are ALL in the totals. A later one may "
                                "replace an earlier one. Decide on the Exceptions sheet.")
            rest = [r for r in records if r["form"] == grp[0]["form"]
                    and (r["payer_tin"] == grp[0]["payer_tin"]
                         or r["payer_name"].upper() == grp[0]["payer_name"].upper())
                    and r.get("_who") == grp[0].get("_who")
                    and not CORRECTION.search(str(r["values"].get("submission_type", "")))]
            if rest:
                warnings.append(f"{name}: a corrected form does not line up with any one original from the "
                                "same payer. Check whether an original is counted as well.")
    if replaced:
        warnings.append(f"{len(replaced)} original form(s) left out of the totals because a corrected form "
                        "replaces them: " + "; ".join(replaced[:5])
                        + (f"; and {len(replaced) - 5} more" if len(replaced) > 5 else "") + ". Confirm.")
    kept = [r for r in records if id(r) not in drop]
    gone = [r for r in records if id(r) in drop]
    for r in gone:
        r["flags"].append(note("NOT IN ANY TOTAL. A corrected form replaces this original. Confirm."))
    return kept, gone, list(dict.fromkeys(warnings))


def merge_wi(files: list[Path]) -> dict:
    """Combine W&I transcripts. The same transcript saved twice is counted once."""
    merged = {"header": {}, "records": [], "unmapped_labels": [], "unknown_forms": [],
              "approx_matches": [], "unmapped_values": {}, "layouts": set(), "source_names": [],
              "warnings": [], "titles": {}, "types": {}, "seen_text": [], "ssn_last4s": []}
    unmapped: dict[str, int] = {}
    unknown: dict[str, int] = {}
    audit = {"printed": 0, "placed": 0, "set_aside": 0, "missing": []}
    seen: list[dict] = []
    for f in files:
        digest = file_digest(f)
        p = parse(f)
        sigs = Counter(_signature(r) for r in p["records"])
        who = (p["header"].get("ssn_last4"), p["header"].get("tax_period"))
        # What no information return holds: stray amounts, warnings, and labels nothing matched.
        rest = (sorted(p["dollar_audit"]["missing"]), sorted(p["warnings"]), p.get("unmapped_values", {}))
        twin = next((s for s in seen if s["digest"] == digest
                     or (sigs and all(who) and (s["who"], s["sigs"], s["rest"]) == (who, sigs, rest))), None)
        if twin:
            merged["source_names"].append(f.name)
            merged["warnings"].append(f"{f.name} is the same transcript as {twin['name']}. "
                                      "It was counted once.")
            continue
        for s in seen:
            shared = sum((s["sigs"] & sigs).values())
            if shared:
                merged["warnings"].append(
                    f"{f.name} and {s['name']} share {shared} identical information return(s). Both "
                    "copies are in the totals. Check whether these files overlap.")
        seen.append({"digest": digest, "who": who, "sigs": sigs, "rest": rest, "name": f.name})
        for k in ("printed", "placed", "set_aside"):
            audit[k] += p["dollar_audit"][k]
        audit["missing"] += p["dollar_audit"]["missing"]
        if not merged["header"]:
            merged["header"] = dict(p["header"])
        if p["header"].get("ssn_last4") and p["header"]["ssn_last4"] not in merged["ssn_last4s"]:
            merged["ssn_last4s"].append(p["header"]["ssn_last4"])
        for r in p["records"]:
            r["_who"] = who
        merged["records"].extend(p["records"])
        merged["source_names"].append(f.name)
        merged["seen_text"].extend(p.get("seen_text", []))
        merged["approx_matches"].extend(p.get("approx_matches", []))
        merged["warnings"].extend(f"{f.name}: {w}" for w in p["warnings"])
        merged["titles"].update(p["titles"])
        for k, v in p["types"].items():          # merge per form; W-2 box 12 codes vary by file
            merged["types"].setdefault(k, {}).update(v)
        for k, v in p.get("unmapped_values", {}).items():
            merged["unmapped_values"].setdefault(k, []).extend(v)
        merged["layouts"].add(p.get("layout", ""))
        for label, count in p["unmapped_labels"]:
            unmapped[label] = unmapped.get(label, 0) + count
        for desig, count in p["unknown_forms"]:
            unknown[desig] = unknown.get(desig, 0) + count
    merged["records"], merged["superseded"], notes = split_superseded(merged["records"])
    merged["warnings"].extend(notes)
    unsettled = sum(1 for r in merged["records"] if r.get("term") == "UNKNOWN")
    if unsettled:
        merged["warnings"].append(f"{unsettled} sale(s) have a term that is not settled, so they are in neither the "
                                  "short-term nor the long-term total. Assign them on the 8949 Detail sheet.")
    if len(seen) > 1:
        merged["header"]["source_file"] = f"{len(seen)} files, first is {seen[0]['name']}"
    merged["dollar_audit"] = audit
    merged["unmapped_labels"] = sorted(unmapped.items(), key=lambda kv: -kv[1])
    merged["unknown_forms"] = sorted(unknown.items())
    if len(merged["ssn_last4s"]) > 1:
        merged["header"]["ssn_last4"] = ", ".join(merged["ssn_last4s"])
    return merged


def pick_return(wi_year: str | None, returns: list[dict], notes: list[str]):
    if not returns:
        return None
    same = [r for r in returns if wi_year and r["year"] == wi_year]
    if not same:
        years = ", ".join(sorted({str(r["year"]) for r in returns}))
        notes.append(f"Return transcript found for {years}, but the W&I transcript is for "
                     f"{wi_year or 'an unknown year'}. No Return Match.")
        return None
    if len({file_digest(r["path"]) for r in same}) > 1:
        notes.append(f"{len(same)} return transcripts for {wi_year}; used {same[0]['path'].name}.")
    return same[0]


def process(wi_infos: list[dict], return_infos: list[dict], out_path: Path,
            report_dir: Path | None = None, always_report: bool = False) -> dict:
    """Build one workbook from classify() results. Returns a summary for the console and roll-up."""
    notes: list[str] = []
    wi_files = [i["path"] for i in wi_infos]
    merged = merge_wi(wi_files)
    years = {i["year"] for i in wi_infos} - {None}
    if not years:
        y = _year_of(merged["header"].get("tax_period"))
        years = {y} if y else set()
    wi_year = next(iter(years)) if len(years) == 1 else None
    if len(years) > 1:
        notes.append("W&I transcripts for more than one tax year were combined. Return Match "
                     "needs one year at a time; use the batch run, which splits by year.")

    recon = None
    ret_info = pick_return(wi_year, return_infos, notes) if wi_year else None
    if ret_info:
        ret = parse_return(ret_info["path"])
        merged["source_names"].append(ret_info["path"].name)
        notes.extend(f"{ret_info['path'].name}: {w}" for w in ret["warnings"])
        recon = reconcile(merged, ret)
        merged["return_match"] = recon
    elif return_infos and not wi_year and len(years) <= 1:
        notes.append("Could not read the tax year from the W&I transcript, so the return transcript "
                     "was not paired.")

    merged["warnings"].extend(notes)
    build(merged, out_path, recon)
    report_path = shared = None
    if always_report or needs_report(merged):
        report_path = write_report(merged, report_dir or out_path.parent, app_version(),
                                   settings()["maintainer"])
        shared = share_report(report_path, report_folder())
        if isinstance(shared, Path):
            report_path, shared = shared, True
    recs = merged["records"]
    cap = [r for r in recs if r["form"] in ("1099-B", "1099-DA")]
    stray = [a for r in recs for _, a in r.get("unmapped_money", [])]
    return {
        "out": out_path,
        "report": report_path,
        "shared": shared,
        "not_recognized": not_recognized(merged),
        "merged": merged,
        "recon": recon,
        "notes": notes,
        "year": wi_year,
        "records": len(recs),
        "capital_transactions": len(cap),
        "capital_proceeds": round(sum(r.get("proceeds") or 0 for r in cap), 2),
        "fed_withheld": round(sum(r["values"].get("fed_withheld") or 0 for r in recs), 2),
        "flagged": sum(1 for r in recs if r["flags"]),
        "unmapped_labels": len(merged["unmapped_labels"]),
        "unknown_forms": [d for d, _ in merged["unknown_forms"]],
        "stray_count": len(stray),
        "stray_total": round(sum(stray), 2),
        "warnings": merged["warnings"],
    }


def _year_of(text):
    import re
    m = re.search(r"(19|20)\d\d", str(text or ""))
    return m.group(0) if m else None
