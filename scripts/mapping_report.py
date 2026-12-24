"""
Exception report: a plain-text file listing what the tool could not map, safe to share.

Contains label names, counts, and the KIND of value each label held. Never contains a
name, address, TIN, account number, dollar amount, date, or the transcript's file name.

Three layers keep client data out:
  1. Values are reduced to a shape ("dollar amount", "date", "ID number", ...). Text is
     shown verbatim only if every word is on a fixed vocabulary of IRS form wording.
  2. Labels with no lowercase letters (legacy layouts print names and addresses in all
     capitals) or with long digit runs are withheld.
  3. Before saving, the finished report is checked against every actual value read from
     the transcript, and anything that matches is blanked.
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime
from functools import lru_cache
from pathlib import Path

try:
    from resources import install_root, resource_path
except ImportError:
    from .resources import install_root, resource_path

VOCAB = set("""
a an the is are be being been to of for which in on as or and by with from not no yes none
box boxes checked unchecked check checkbox nothing x true false n na applicable
original document documents corrected correction void amended final
short long term short-term long-term second notice filing requirement fatca
irs reported reporting report cost other basis transaction transactions digital asset assets
normal distribution distributions significant transferor transferee us u s property services received
ira sep simp simple roth rmd aggregate amount collectibles qof gross net proceeds covered noncovered
indicator code partner partners partnership share shareholder shareholders income deductions credits
etc beneficiary beneficiaries estate trust general limited domestic foreign individual corporation
c llc exempt same payer borrower address recipient different required minimum subsequent year
participant has reached died disabled unknown if period met exception applies because
early premature death disability rollover direct charitable qualified annuity plan plans
""".split())

DATE_RE = re.compile(r"^\d{1,2}[-/]\d{1,2}[-/]\d{2,4}$")
ID_RE = re.compile(r"^[\dX*]{2,3}-[\dX*]{2,7}(-[\dX*]{4})?\*?$", re.I)
# Masked IDs as TDS prints them: XXXXX1234 (EIN), XXXXXXX1234 (account number).
MASKED_RE = re.compile(r"^[X*]{3,}[\dX]{2,6}\*?$", re.I)
NUM_RE = re.compile(r"^-?[\d,]+(\.\d+)?$")
PCT_RE = re.compile(r"^-?[\d.]+\s*%$")
MONEY_RE = re.compile(r"^\(?-?\$\s*-?[\d,]+(?:\.\d{1,2})?\s*\)?$")


def _vocab_only(text: str) -> bool:
    if re.search(r"\d", text):
        return False
    words = re.findall(r"[a-z]+", text.lower())
    return bool(words) and all(w in VOCAB for w in words)


def value_shape(v: str) -> str:
    v = (v or "").strip()
    if not v:
        return "empty"
    if v.startswith("$NEXTLINE:"):
        return "dollar amount, printed on the next line"
    if MONEY_RE.match(v):
        return "dollar amount"
    if v in ("00-00-0000", "00/00/0000"):
        return "date placeholder 00-00-0000"
    if DATE_RE.match(v):
        return "date"
    if ID_RE.match(v) or MASKED_RE.match(v):
        return "ID number"
    if PCT_RE.match(v):
        return "percentage"
    if NUM_RE.match(v):
        return "number"
    if _vocab_only(v) and len(v) <= 80:
        return f'"{v}"'
    return f"text, {len(v.split())} word(s), withheld"


TEMPLATE_WORDS = set(re.findall(r"[a-z0-9]+", """
transcript to excel mapping exception report safe share contains label names counts value types only addresses
tins account numbers dollar amounts dates file checked automatically against actual values before
saving send this tool version created tax year type layout records forms present under unrecognized
labels unmapped times seen what looked like approximately confirm these right privacy withheld because
they name address id items blanked final check wage income fin printed line labeled party blocks
possible withholding empty next placeholder percentage number text word words
1099 1098 1097 5498 3921 3922 1065 1041 1120 1042 w 2 w2 w 2g k 1 k1 ssa rrb da int div misc nec
b r g k oid s c a patr sa q ltc h qa sb ls cap e t f esa
""".lower()))


# Ordinary words a new IRS label could use. With the field map's own words, these are the only
# words a label may show. Month names are left out because several are also people's names.
LABEL_WORDS = set("""
additional adjusted administrative alimony allotment assessed assistance attributable available
building calendar carryover child claimed commission contributed coupon crypto cryptocurrency
currency daily deceased deductible deemed default deferral depreciation designation discharge
elected election eligible emergency energy equipment excise expense facility farm filed fiscal
forgiven forgiveness fringe full household housing installment institution interests investments job
lease leave lump marketplace maximum medicaid member military monthly moving national new old
operating options overtime owner partial payable political post pre prepaid previous primary prize
prizes protection public purpose qualify rate recovery reduced reduction refundable regular
reinvested relief remaining residential retiree returned reversed salaries salary scholarship
separate separation settlement spouse standard stipend subject sum supplemental surviving survivor
taxpayer temporary tip travel tribal uncollected undistributed untaxed vacation veterans workers yield
""".split())
MONTHS = set("""jan january feb february mar march apr april may jun june jul july aug august sep sept september
oct october nov november dec december""".split())
SHORT_FORMS = {"w-2", "w-2g", "w2", "w2g", "k-1", "k-3", "k1", "k3"}
FORM_RE = re.compile(r"(?:[A-Z]{1,3}-)?\d{3,4}(?:-[A-Z]{1,2})?")


@lru_cache(maxsize=1)
def _label_words() -> frozenset[str]:
    return frozenset((_trusted_words() | LABEL_WORDS) - MONTHS)


def _safe_label(label: str) -> str | None:
    """A label with "..." in place of every word or number that is not ordinary form wording.
    None when nothing useful is left, or when it is all capitals, like a name or address line."""
    if len(label) > 3 and not re.search(r"[a-z]", label):
        return None
    words, out, before, earlier = _label_words(), [], "", ""
    for token in label.split():
        core = token.strip("().,:;'\"").lower()
        parts = re.findall(r"[a-z]+|\d+", core)
        if not re.fullmatch(r"[\w().,:;'\"/&%-]*", token, re.A):
            ok = False
        elif not re.search(r"\d", core):
            ok = all(w in words for w in parts)
        elif before in ("box", "boxes") and earlier in ("p.o", "po", "o", "office"):
            ok = False                    # a PO box, not a box on a form
        elif before in ("box", "boxes", "line", "code", "part", "tier"):
            ok = bool(re.fullmatch(r"\d{1,2}[a-z]?", core))
        else:                             # a form or section number the tool already knows
            pieces = re.split(r"[-/]", core)
            ok = core in SHORT_FORMS or all(
                w in words and (len(w) > 2 or w.isalpha()) and not re.fullmatch(r"0+|20\d\d", w) for w in pieces)
        if ok:
            out.append(token)
        elif not out or out[-1] != "...":
            out.append("...")
        before, earlier = core, before
    text = " ".join(out)
    return text if re.search(r"[A-Za-z]{2}", text) else None


def _safe_form(form: str) -> str:
    return form if form.lower() in _known_forms() or FORM_RE.fullmatch(form) else "(form name withheld)"


@lru_cache(maxsize=1)
def _known_forms() -> frozenset[str]:
    import yaml
    fm = yaml.safe_load(resource_path("reference", "field_map.yaml").read_text(encoding="utf-8"))
    return frozenset(str(k).lower() for k in fm.get("forms", fm))


def _trusted_words() -> set[str]:
    """Words that are IRS form wording, not client data: never blank these."""
    words = set(VOCAB) | TEMPLATE_WORDS
    try:
        import yaml
        fm = yaml.safe_load(resource_path("reference", "field_map.yaml").read_text(encoding="utf-8"))

        def walk(node):
            if isinstance(node, dict):
                for k, v in node.items():
                    words.update(re.findall(r"[a-z0-9]+", str(k).lower()))
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)
            elif isinstance(node, str):
                words.update(re.findall(r"[a-z0-9]+", node.lower()))
        walk(fm)
    except Exception:
        pass
    return words


def _sensitive_strings(merged: dict) -> set[str]:
    out: set[str] = set()
    for rec in merged["records"] + (merged.get("superseded") or []):
        for k in ("payer_name", "payer_tin"):
            if rec.get(k):
                out.add(str(rec[k]))
        for k, v in rec.get("values", {}).items():
            if isinstance(v, str) and k not in ("submission_type",):
                out.add(v)
        for v in rec.get("raw", {}).values():
            if isinstance(v, str):
                out.add(v)
    out.update(merged.get("seen_text", []))
    h = merged.get("header") or {}
    if h.get("ssn_last4"):
        out.add(str(h["ssn_last4"]))
    for src in merged.get("source_names", []):
        out.add(Path(src).stem)
        out.update(re.split(r"[^A-Za-z0-9]+", Path(src).stem))
    trusted = _trusted_words()
    keep = set()
    for s in out:
        s = s.strip()
        if len(s) < 4 or _vocab_only(s):
            continue
        tokens = re.findall(r"[a-z0-9]+", s.lower())
        if tokens and all(t in trusted for t in tokens):
            continue                      # entirely IRS wording, e.g. "Transcript" or "1098"
        if re.fullmatch(r"(19|20)\d\d", s) or re.fullmatch(r"0+", s):
            continue                      # bare years and zero placeholders are not client data
        keep.add(s)
    return keep


def build_report(merged: dict, version: str, maintainer: str) -> tuple[str, int]:
    recs = merged["records"]
    h = merged.get("header") or {}
    year = re.search(r"(19|20)\d\d", str(h.get("tax_period") or ""))
    forms: dict[str, int] = {}
    for r in recs:
        forms[r["form"]] = forms.get(r["form"], 0) + 1
    stray = sum(len(r.get("unmapped_money", [])) for r in recs)

    L = []
    L.append("TRANSCRIPT TO EXCEL: EXCEPTION REPORT")
    L.append('Built to leave out client data. "..." marks words, names, numbers and amounts that were')
    L.append("left out. No automatic check is perfect, so look it over before you share it.")
    L.append(f"Send this file to {maintainer}.")
    L.append("")
    L.append(f"Tool version:     {version}")
    L.append(f"Created:          {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    L.append(f"Tax year:         {year.group(0) if year else 'not stated'}")
    L.append(f"Transcript type:  {h.get('transcript_type') or 'not stated'}")
    L.append(f"Layout:           {'; '.join(sorted(x for x in merged.get('layouts', []) if x)) or 'unknown'}")
    L.append(f"Records:          {len(recs)}")
    L.append("Forms present:    " + ", ".join(f"{_safe_form(k)} x{v}" for k, v in sorted(forms.items())))
    L.append(f"Dollar amounts not placed in a box: {stray}")
    L.append(f"Dollar amounts printed but not read: {len(_missed(merged))}")
    L.append("")

    L.append("UNRECOGNIZED FORM TYPES")
    for d, n in merged.get("unknown_forms") or []:
        L.append(f"  {_safe_form(d)}  x{n}")
    if not merged.get("unknown_forms"):
        L.append("  none")
    L.append("")

    L.append("UNMAPPED LABELS   form | label | times seen | what the values looked like")
    withheld = 0
    vals = merged.get("unmapped_values", {})
    for key, n in merged.get("unmapped_labels") or []:
        form, _, label = key.partition(" | ")
        safe = _safe_label(label)
        if safe is None:
            withheld += 1
            continue
        shapes: dict[str, int] = {}
        for v in vals.get(key, []):
            sh = value_shape(v)
            shapes[sh] = shapes.get(sh, 0) + 1
        desc = "; ".join(f"{k} x{c}" for k, c in sorted(shapes.items(), key=lambda kv: -kv[1])) or "no value"
        note = "   << possible withholding" if "withh" in label.lower() else ""
        L.append(f"  {_safe_form(form)} | {safe} | {n} | {desc}{note}")
    if not merged.get("unmapped_labels"):
        L.append("  none")
    L.append("")

    L.append("LABELS MATCHED APPROXIMATELY   confirm these are right")
    for lbl, how in merged.get("approx_matches") or []:
        form, _, label = lbl.partition(" | ")
        safe = _safe_label(label)
        if safe is None:
            withheld += 1
            continue
        L.append(f"  {_safe_form(form)} | {safe} -> {how}")
    if not merged.get("approx_matches"):
        L.append("  none")
    L.append("")

    L.append("AMOUNTS THAT COULD NOT BE READ   form | label | times seen")
    unread: dict[str, int] = {}
    for r in recs:
        for label, _ in r.get("unreadable_money", []):
            safe = _safe_label(label)
            withheld += safe is None
            if safe:
                unread[f"{_safe_form(r['form'])} | {safe}"] = unread.get(f"{_safe_form(r['form'])} | {safe}", 0) + 1
    L += [f"  {k} | {n}" for k, n in sorted(unread.items())] or ["  none"]
    L.append("")

    L.append("FLAGGED FOR REVIEW   form | note | times seen")
    notes: dict[str, int] = {}
    for r in recs + (merged.get("superseded") or []):
        for note in r["flags"]:
            key = f"{_safe_form(r['form'])} | {getattr(note, 'safe', '...')}"
            notes[key] = notes.get(key, 0) + 1
    L += [f"  {k} | {n}" for k, n in sorted(notes.items())] or ["  none"]
    L.append("")

    rm = merged.get("return_match")
    if rm and rm.get("compared"):
        missing = [r for r in rm["rows"] if r["status"] == "Not found on return transcript"]
        L.append("RETURN TRANSCRIPT LINES NOT FOUND   the W&I side has activity, but no matching")
        L.append("return transcript line was read. Usually new IRS wording; add it to return_map.yaml.")
        for r in missing:
            keys = ", ".join(r["ret"] + (r.get("ret_alt") or []))
            L.append(f"  check {r['id']} | looked for keys: {keys}")
        if not missing:
            L.append("  none")
        L.append("")

    text = "\n".join(L)
    redacted = 0
    for s in sorted(_sensitive_strings(merged), key=len, reverse=True):
        pat = re.compile(re.escape(s), re.I)
        text, n = pat.subn("[withheld]", text)
        redacted += n
    text += "\nPRIVACY\n"
    text += f"  Labels withheld because they looked like a name, address, or ID: {withheld}\n"
    text += f"  Items blanked by the final check against transcript values: {redacted}\n"
    return text, redacted


def write_report(merged: dict, folder: Path, version: str, maintainer: str) -> Path:
    text, _ = build_report(merged, version, maintainer)
    # Several reports can be saved in the same second, so the name gets a random ending.
    path = folder / f"exception-report-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}.txt"
    path.write_text(text, encoding="utf-8")
    return path


def share_report(report: Path, folder: Path | str | None) -> Path | bool | None:
    """Move a report to the chosen folder and return its new place. None when no folder is set,
    False when it failed. A failure never stops the run: the report stays next to the workbook."""
    if folder is None:
        return None
    if not folder:
        return False
    try:
        if folder.parent == install_root():
            folder.mkdir(exist_ok=True)         # the tool's own folder for them; make it again if deleted
        moved = folder / report.name
        if moved == report:
            return report
        with open(moved, "x", encoding="utf-8") as fh:
            fh.write(report.read_text(encoding="utf-8"))
    except (OSError, ValueError):       # ValueError: the setting is not readable as a path
        return False
    try:
        report.unlink()
    except OSError:
        pass                            # an extra copy next to the workbook does no harm
    return moved


def _missed(merged: dict) -> list:
    return (merged.get("dollar_audit") or {}).get("missing") or []


def not_recognized(merged: dict) -> bool:
    """Something the tool should learn, as opposed to an item it read and flagged for review."""
    rm = merged.get("return_match") or {}
    rm_missing = any(r["status"] == "Not found on return transcript" for r in rm.get("rows", []))
    return bool(merged.get("unmapped_labels") or merged.get("unknown_forms")
                or merged.get("approx_matches") or rm_missing
                or _missed(merged) or any(r.get("unreadable_money") for r in merged["records"]))


def needs_report(merged: dict) -> bool:
    """Every workbook with something on its Exceptions sheet gets a report."""
    return not_recognized(merged) or any(r["flags"] for r in merged["records"] + (merged.get("superseded") or []))
