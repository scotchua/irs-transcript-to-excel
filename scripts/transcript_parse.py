"""
Parse an IRS Wage & Income (TDS) transcript into normalized records.

Input:  text-layer PDF, or a .txt file of extracted or pasted transcript text.
Output: dict with 'header', 'records', 'unmapped_labels', 'unknown_forms', 'warnings'.

Every information return on the transcript is parsed, not only Form 1099-B.
1099-B additionally gets term and Form 8949 box resolution.

No network calls. Nothing leaves the machine.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

try:
    from resources import resource_path
except ImportError:  # imported as part of a package rather than a script
    from .resources import resource_path

FIELD_MAP_PATH = resource_path("reference", "field_map.yaml")

# K-1s print as "Schedule K-1 1065" (or 1120-S, 1041) with no "Form" in front, so the
# generic header pattern never saw them and their lines fell into the previous record.
K1_LINE_RE = re.compile(r"^\s*(?:Form\s+)?Schedule\s+K-1\b", re.I)
K1_ENTITY_RE = re.compile(r"\b(1065|1120-?S|1041)\b", re.I)
K1_ENTITY_FORMS = {"1065", "1120S", "1120-S", "1041"}
# W-2 box 12 prints one label per code, e.g. 'Code "AA" Designated Roth Contributions...'.
BOX12_RE = re.compile(r'^\s*Code\s*"?([A-Z]{1,2})"?(?:\s|$)', re.I)
FORM_HEADER_RE = re.compile(r"^\s*Form\s+(?P<desig>[A-Z0-9][A-Z0-9\-]{0,15})\b(?P<rest>.*)$", re.I)
# "Form 1099-B Indicator: Yes" is a field on some other form, not the start of a 1099-B.
FORM_FIELD_RE = re.compile(r"^[^:]*\b(?:indicator|code|box|check\s?box|number|amount)\s*:", re.I)
INFO_FORM_LINE = re.compile(r"^\s*(?:Form\s+(?:1099|1098|1097|5498|W-2|1042-S|SSA|RRB|3921|3922)|"
                            r"(?:Form\s+)?Schedule\s+K-1\b)", re.I)
_PERIOD = (r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+(?:\d{1,2},\s*)?"
           r"|\d{1,2}[-/]\d{1,2}[-/])?(?:19|20)\d\d(?!\d)")
INFO_RETURN_RE = re.compile(r"^(1099|1098|5498|W-2|1042|SSA|RRB|3921|3922|1097)", re.I)
LABEL_RE = re.compile(r"^\s*(?P<label>(?=(?:[0-9]+%\s*)?[0-9]*[A-Za-z])[A-Za-z0-9][A-Za-z0-9 ,.'\"()/&%#$\-]{1,90}?)\s*:\s*(?P<value>.*)$")
MONEY_RE = re.compile(r"^\(?-?\$?\s*-?[\d,]+(?:\.\d{1,2})?\s*\)?$")
BOX_RE = re.compile(r"\(?(?:(?:BOX|CODE)\s*)?([A-L])\)?")
# Strict amount: commas only between groups of three, a dollar sign only in front, at most two
# decimals. "$33,07" or "$1.234,56" is a misread scan, not a number to guess at.
AMOUNT_RE = re.compile(r"^(?P<open>\()?\s*(?P<neg>-?\s*\$?\s*-?)\s*"
                       r"(?P<num>(?:[1-9]\d{0,2}(?:,\d{3})+|\d+)(?:\.(?P<dec>\d+))?|\.(?P<cents>\d{2}))"
                       r"\s*(?P<close>\))?$")
# Per-share prices are the only dollar fields printed with more than two decimals.
PER_SHARE_FIELDS = {"exercise_price", "exercise_price_paid", "fmv_exercise", "fmv_grant"}
# Anything that looks like a printed dollar amount, readable or not.
DOLLAR_RE = re.compile(r"(?:\d[\d,.]*)?\$\s*-?\s*[.,]*\d[\d,.]*|\d[\d,.]*\$")
# Printed as currency: a dollar sign, exactly two decimals, or commas between thousands.
CURRENCY_RE = re.compile(r"\$|^\(?-?(?:[\d,]+\.\d{2}|\d{1,3}(?:,\d{3})+)\)?$")
# Labels whose numbers are not dollars, even with two decimals. A percent or rate over 100 is an
# amount that happens to have that word in its label ("28% Rate Gain").
NOT_MONEY_RE = re.compile(r"per share|\bshares\b|quantity|number|units|\bdate\b", re.I)
RATE_RE = re.compile(r"percent|%|\brate\b", re.I)
# Lines the IRS prints at a page break, between a label and its amount.
PAGE_BREAK_RE = re.compile(r"^\s*(?:this product contains sensitive taxpayer data|"
                           r"wage and income transcript|page\s+\d+(?:\s+of\s+\d+)?|\d+\s+of\s+\d+)\s*$", re.I)

# Capital-asset forms that run through term and Form 8949 box resolution.
CAP_FORMS = {"1099-B", "1099-DA"}
# The four lines that settle a sale's term and box. Whatever prints for them, below the label,
# wrapped or repeated, is read or flagged, never dropped.
SALE_LINES = {"term": "term", "box_8949": "Form 8949 box", "basis_reported": "basis reported",
              "noncovered": "noncovered security"}
REPEAT = " | "                         # joins different answers when one of those lines repeats
# 2025 Form 8949: digital assets reported on 1099-DA use boxes G-L, never A-F.
DA_SHIFT = {"A": "G", "B": "H", "C": "I", "D": "J", "E": "K", "F": "L"}
# Whole-answer patterns for Form 8949 checkbox prose and term lines, after _clean().
PROSE_8949_RE = re.compile(
    r"^(?P<term>short|long)[- ]term "
    r"(?:digital asset )?"
    r"(?:"
    r"transactions? for which the cost or other basis is (?P<not>not )?being reported to the irs"
    r"|transactions? (?P<unrep>not reported (?:to you )?on form 1099-(?:b|da))"
    r")$"
)
# A term answer may be followed by plain nouns, such as "capital gain or (loss)". PDF text can
# lose spaces, so they are optional.
_NOUN = r"(?:gains?|loss(?:es)?|income|\(loss(?:es)?\))"
_TERM_ITEM = (r"(?:(?:short|long)(?:[- ]?term)?|ordinary)"
              rf"(?:[- ]?(?:capital ?)?{_NOUN}(?:(?: ?or ?| ?and ?| ?/ ?){_NOUN}| ?\(loss(?:es)?\))?)?")
TERM_LINE_RE = re.compile(rf"{_TERM_ITEM}(?:(?: ?[,;/&+-] ?(?:(?:or|and) )?| (?:or|and) | ){_TERM_ITEM}"
                          rf"| ?\({_TERM_ITEM}\))*")
DASH_RE = re.compile(r"\s*[-\u2010-\u2015\u2212]\s*")


class Note(str):
    """A review note. `safe` is the same note with "..." wherever it would quote the transcript."""
    safe = "..."


def note(text: str, *parts) -> Note:
    """Every review note is written this way: fixed wording, with {} where a value from the
    transcript goes. The exception report shows only the fixed wording."""
    n = Note(text.format(*parts))
    n.safe = re.sub(r"\{[^{}]*\}", "...", text)
    return n


def _clean(raw) -> str:
    """Trim, collapse spaces, lowercase, read any dash as a hyphen, and ignore one trailing period."""
    s = DASH_RE.sub("-", " ".join(str(raw or "").lower().split()))
    return s[:-1].rstrip() if len(s) > 1 and s.endswith(".") else s


def classify_8949_prose(text: str):
    """TDS prints the 8949 checkbox as prose, not a letter.

    Returns (box, term, source) with None for anything the prose does not say.
    Only a full IRS sentence sets the box; partial text can at most supply a
    plainly named term and is still flagged as unreadable by the caller.
    Example real value: "Long term transaction for which the cost or other
    basis is being reported to the IRS" -> box D.
    """
    t = _clean(text)
    if not t:
        return None, None, None
    m = PROSE_8949_RE.fullmatch(t)
    if m:
        term = "LT" if m.group("term") == "long" else "ST"
        basis = "unreported_form" if m.group("unrep") else ("no" if m.group("not") else "yes")
        box = {("ST", "yes"): "A", ("ST", "no"): "B", ("ST", "unreported_form"): "C",
               ("LT", "yes"): "D", ("LT", "no"): "E", ("LT", "unreported_form"): "F"}[(term, basis)]
        return box, term, "8949 checkbox prose on transcript"
    has_lt = bool(re.search(r"\blong[- ]term\b", t))
    has_st = bool(re.search(r"\bshort[- ]term\b", t))
    other = (has_lt and bool(re.search(r"\bshort\b", t))) or (has_st and bool(re.search(r"\blong\b", t)))
    negated = bool(re.search(r"\b(?:not|non|no)[- ]+(?:a )?(?:short|long)[- ]term\b", t))
    if has_lt != has_st and not other and not negated:
        return None, ("LT" if has_lt else "ST"), "8949 prose, partial"
    return None, None, None

TRUE_TOKENS = {"yes", "y", "true", "1", "x", "checked", "box checked"}

# A second TDS layout labels each party block ("Name:", "Street Address:", "TIN:")
# instead of printing a bare name under the FIN. The same labels repeat for the
# payer and the recipient, so the parser tracks which party block it is inside.
PAYER_MARKERS = {"payer", "trustee", "filer", "lender", "employer", "trusteesorissuersname",
                 "recipientlender", "trusteeissuer", "issuer", "corporation", "partnership",
                 "estateortrust", "estate", "trust", "creditor", "donee", "broker", "insurer",
                 "issuerprovider"}
RECIPIENT_MARKERS = {"recipient", "participant", "transferor", "employee", "borrower",
                     "student", "debtor", "payerborrower", "shareholder", "partner",
                     "beneficiary", "donor", "insured", "customer"}
PARTY_NAME = {"name"}
PARTY_NAME_CONT = {"namecont"}
PARTY_TIN = {"taxpayeridentificationnumbertin", "tin"}
PARTY_ADDRESS = {"streetaddress", "streetaddresscont", "citystateandzipcode"}

# Territorial wage statements are W-2s for this tool's purposes, flagged for review.
TERRITORIAL_W2 = {"W-2GU", "W-2AS", "W-2VI", "W-2CM"}
DOT_LEADER_RE = re.compile(r"^\s*(?P<label>(?=[0-9]*[A-Za-z])[A-Za-z0-9][A-Za-z0-9 ,'\"()/&%#$\-]{1,90}?)\s*\.{3,}\s*(?P<value>\S.*)$")
IRS_MESSAGES = [
    (re.compile(r"no record of return filed", re.I),
     "IRS printed 'No record of return filed'. Early in the season this means income documents "
     "have not posted yet; otherwise the period has no information returns on file."),
    (re.compile(r"4506-?T|exceed|too many|maximum number", re.I),
     "IRS message suggests the transcript hit its size limit (about 85 documents online, 999 "
     "through TDS). Request forms individually and run the tool on the folder."),
    (re.compile(r"cannot be processed|Practitioner Priority Service", re.I),
     "IRS blocked this transcript (often an identity-theft hold). Contact Practitioner Priority "
     "Service; the transcript is incomplete."),
]

UNSET_TOKENS = {"", "nothing checked", "box not checked", "not checked", "no", "n", "0",
                "00-00-0000", "0.00", "$0.00"}


# A plain no. Anything else that is not a yes, such as N/A, does not answer the question.
NO_TOKENS = {"no", "n", "false", "0", "not checked", "box not checked", "nothing checked", "unchecked"}


def indicator_set(raw) -> bool:
    """True when an IRS checkbox-style field says something other than 'not checked'."""
    v = " ".join(str(raw or "").lower().split())
    return bool(v) and v not in UNSET_TOKENS and not v.startswith("box not checked")

# Characters that are legal in a PDF but illegal in the XML inside an .xlsx.
# Real transcripts contain them: a NUL byte appears where the fraction glyph in
# "59 1/2" should be on the 1099-R code T description, because of a font encoding
# quirk in the IRS PDF. Left alone, openpyxl raises and the whole run dies.
ILLEGAL_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
LOST_GLYPH = "\ufffd"


def sanitize(text: str) -> tuple[str, bool]:
    """Return (safe_text, had_illegal). Marks losses rather than hiding them.

    A dropped character is replaced with U+FFFD so a reviewer can see something
    was lost. Silently deleting it would turn "reached 59 1/2" into "reached 59",
    which changes the meaning of a distribution-code description.
    """
    if not text:
        return text, False
    cleaned = ILLEGAL_XML.sub(LOST_GLYPH, text)
    return cleaned, cleaned != text


_NORM_SUBS = [
    (re.compile(r"\(optional\)"), " "),          # "Account Number (Optional)"
    (re.compile(r"&"), " and "),
    (re.compile(r"\bno\.\s*(?=of\b)"), "number "), # "No. of Shares Transferred"
    (re.compile(r"\bprinciple\b"), "principal"),  # IRS prints "Outstanding Mortgage Principle"
    (re.compile(r"\bamt\b"), "amount"),
    (re.compile(r"\brec'?d\b"), "received"),     # "Aggregate amount rec'd"
]


def _norm(s: str) -> str:
    """Normalize a label for matching. Applied identically to field_map aliases and to
    printed labels, so a synonym added here can never break an existing exact match."""
    t = s.lower()
    for pat, rpl in _NORM_SUBS:
        t = pat.sub(rpl, t)
    return re.sub(r"[^a-z0-9]", "", t)


def _loose(s: str) -> str:
    """Tolerant form of a normalized label: drops one trailing 'indicator', 'code',
    'amount' or 'box', then a trailing plural 's'. Real transcripts print
    'Ordinary Dividend' where the form says 'Ordinary Dividends', and
    'Type of Gain or Loss Code' where another layout says 'Type of gain or loss'."""
    s = re.sub(r"(19|20)\d\d$", "", s)           # "Net Benefits for 2025"
    for suf in ("indicator", "checkbox", "code", "amount", "box"):
        if s.endswith(suf) and len(s) > len(suf) + 4:
            s = s[:-len(suf)]
            break
    return s[:-1] if s.endswith("s") else s


def _tolerant(fmap: dict, form: str, nl: str):
    """Second-chance match for a label that missed exactly. Returns (field, vtype, how)
    or None. Only accepts an unambiguous answer."""
    loose_idx = fmap["loose"].get(form, fmap["loose_common"])
    cands = loose_idx.get(_loose(nl), set())
    if len(cands) == 1:
        field, vtype = next(iter(cands))
        return field, vtype, "plural or suffix difference"
    if len(nl) >= 8:
        aliases = fmap["aliases"].get(form, fmap["aliases_common"])
        hits = {(f, t) for a, f, t in aliases if a.startswith(nl) and a != nl}
        if len(hits) == 1:
            field, vtype = next(iter(hits))
            return field, vtype, "label printed truncated"
    return None


def load_field_map(path: Path = FIELD_MAP_PATH) -> dict:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))

    def flatten(section: dict) -> dict:
        out = {}
        for vtype in ("money", "date", "text"):
            for field, aliases in (section.get(vtype) or {}).items():
                for alias in aliases:
                    out.setdefault(_norm(alias), (field, vtype))
        return out

    common = flatten(raw.get("common") or {})
    forms, titles, types = {}, {}, {}

    def loose_index(flat: dict) -> dict:
        idx = {}
        for alias, ft in flat.items():
            idx.setdefault(_loose(alias), set()).add(ft)
        return idx
    for desig, spec in (raw.get("forms") or {}).items():
        # YAML reads bare designators like 1098 and 5498 as integers.
        key = str(desig).upper()
        forms[key] = {**common, **flatten(spec)}
        titles[key] = spec.get("title") or key
        for vtype in ("money", "date", "text"):
            for field in (spec.get(vtype) or {}):
                types.setdefault(key, {})[field] = vtype
    all_aliases = set(common)
    for v in forms.values():
        all_aliases |= set(v)
    return {
        "all_aliases": all_aliases,
        "loose": {k: loose_index(v) for k, v in forms.items()},
        "loose_common": loose_index(common),
        "aliases": {k: [(a, f, t) for a, (f, t) in v.items()] for k, v in forms.items()},
        "aliases_common": [(a, f, t) for a, (f, t) in common.items()],
        "common": common,
        "forms": forms,
        "titles": titles,
        "types": types,
        "ignored": {_norm(x) for x in (raw.get("ignored_labels") or [])},
    }


# ---------------------------------------------------------------- extraction

def _prepare_lines(lines: list[str], all_aliases: set[str]) -> list[str]:
    """Undo two print artifacts before parsing.

    - Dot leaders: 'Label..........$0.00' becomes 'Label: $0.00'.
    - Wrapped labels: a line with no colon followed by a 'Label: value' line is joined
      when the combined label is a known alias anywhere in the field map, or when it is a
      W-2 box 12 code label ('Code "Z" Income under section 409A on a nonqualified Deferred'
      / 'Compensation plan: $0.00'). Payer names never join: the result would not be an alias.
    """
    out: list[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ":" not in ln:
            dm = DOT_LEADER_RE.match(ln)
            if dm:
                ln = f"{dm.group('label').rstrip()}: {dm.group('value')}"
        if ":" not in ln and ln.strip() and i + 1 < len(lines):
            nm = LABEL_RE.match(lines[i + 1])
            if nm:
                joined = f"{ln.strip()} {nm.group('label').strip()}"
                if BOX12_RE.match(ln) or _norm(joined) in all_aliases:
                    out.append(f"{joined}: {nm.group('value').strip()}")
                    i += 2
                    continue
        out.append(ln)
        i += 1
    return out


def extract_text(path: Path, max_pages: int | None = None) -> tuple[list[str], list[str]]:
    warnings: list[str] = []
    if path.suffix.lower() in {".txt", ".text"}:
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:  # saved by an older Windows program
            text = raw.decode("cp1252", errors="replace")
        lines = text.splitlines()
        return (lines[:120 * max_pages] if max_pages else lines), warnings

    import pdfplumber

    pages = []
    with pdfplumber.open(str(path)) as pdf:
        for i, page in enumerate(pdf.pages, 1):
            if max_pages and i > max_pages:
                break
            txt = page.extract_text(x_tolerance=1.5, y_tolerance=3) or ""
            if len(txt.strip()) < 40:
                warnings.append(
                    f"Page {i} yielded almost no text. Likely a scanned image. OCR it in "
                    f"Adobe Acrobat (Scan & OCR, Recognize Text) or pull a fresh copy from TDS."
                )
            pages.append(txt)
    return "\n".join(pages).splitlines(), warnings


# ---------------------------------------------------------------- normalizing

def to_money(raw, per_share: bool = False):
    """Read a printed amount, or None when it is not cleanly one. Never guesses: the caller
    flags what could not be read."""
    if raw is None:
        return None
    m = AMOUNT_RE.match(str(raw).strip())
    if not m or bool(m.group("open")) != bool(m.group("close")):
        return None
    if len(m.group("dec") or "") > 2 and not per_share:
        return None
    minus = m.group("neg").count("-")
    if minus > 1 or (minus and m.group("open")):
        return None
    v = float(m.group("num").replace(",", ""))
    return -v if minus or m.group("open") else v


def is_long_term(acquired: date, sold: date) -> bool:
    """Held more than one year. The count starts the day after purchase, so a sale on the
    one-year anniversary is short-term, leap year or not."""
    start = acquired + timedelta(days=1)
    try:
        year_later = start.replace(year=start.year + 1)
    except ValueError:                      # started on February 29
        year_later = date(start.year + 1, 3, 1)
    return sold >= year_later


def to_date(raw):
    if not raw:
        return None
    s = str(raw).strip()
    if s.lower() in {"various", "var"}:
        return "VARIOUS"
    if s in {"00-00-0000", "00/00/0000"}:
        return "NOT PROVIDED"
    for fmt in ("%m-%d-%Y", "%m/%d/%Y", "%Y-%m-%d", "%m-%d-%y", "%m/%d/%y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def form_header(line: str, known: set[str], pending):
    """The match for a line that opens a new form, or None. "Form 8949 Code: A" is a field and
    "Form Labs LLC" is a payer; neither may cut the current form in two."""
    m = FORM_HEADER_RE.match(line)
    if not m:
        return None
    desig, rest = m.group("desig").upper(), m.group("rest")
    if FORM_FIELD_RE.match(rest):
        return None
    if (desig in known or desig in TERRITORIAL_W2 or INFO_RETURN_RE.match(desig) or desig == "K-1"
            or desig in K1_ENTITY_FORMS or "schedule k-1" in m.group("rest").lower()):
        return m
    if rest.lstrip().startswith(":") and desig != "8949" and re.search(r"\d", desig):
        return m
    if ":" in line or not re.search(r"\d", desig) or (pending and pending[0] == "payer_name"):
        return None
    return m


def tax_period(lines: list[str]) -> str | None:
    """The period this transcript covers, from the lines above its first form. The wording and
    the layout vary, so take the first year printed after "Tax Period" on the same line, or a
    month-end date alone on the next line. Another date on the line, such as the request date,
    or a K-1's own period, is never used."""
    top = []
    for ln in lines[:80]:
        if INFO_FORM_LINE.match(ln):
            break
        if ln.strip():
            top.append(ln.strip())
    for ln, below in zip(top, top[1:] + [""]):
        m = re.search(r"(?<!beginning )(?<!ending )\btax\s+periods?\b(.*)", ln, re.I)
        if not m:
            continue
        rest = re.split(r"\b(?:request|response|received)\s+date\b|\btracking\b|\b[st]in\b|\bssn\b",
                        m.group(1), flags=re.I)[0]
        found = re.search(_PERIOD, rest, re.I) or re.search(r"(?<!\d)(?:19|20)\d\d", rest)
        if found:
            return found.group(0)
        if not re.search(r"\d", m.group(1)) and re.fullmatch(_PERIOD, below, re.I) \
                and not re.match(r"\d+[-/](?:0?\d|1\d|2[0-7])[-/]", below):
            return below
    for ln in top:
        m = re.search(rf"\btax\s+years?(?:\s+requested)?\s*:?\s*({_PERIOD})", ln, re.I)
        if m:
            return m.group(1)
    return None


def is_true(raw) -> bool:
    return bool(raw) and _clean(raw) in TRUE_TOKENS


# ---------------------------------------------------------------- main parse

def parse(path: Path) -> dict:
    fmap = load_field_map()
    lines, warnings = extract_text(path)
    lines = _prepare_lines(lines, fmap["all_aliases"])
    known = set(fmap["forms"])
    for pat, msg in IRS_MESSAGES:
        if any(pat.search(ln) for ln in lines):
            warnings.append(msg)

    header = {"source_file": path.name, "tax_period": tax_period(lines), "request_date": None,
              "transcript_type": None, "ssn_last4": None}
    records: list[dict] = []
    unmapped: dict[str, int] = {}
    unknown_forms: dict[str, int] = {}
    unmapped_values: dict[str, list] = {}
    seen_text: list[str] = []          # in memory only, for the mapping report's privacy check
    dyn_types: dict[str, dict] = {}
    labeled_seen = False
    approx: dict[str, str] = {}
    current = None
    pending = None
    gap = False                        # a blank line or page break since the waiting label
    ignored_money: list[str] = []      # amounts under labels the field map says to ignore

    for raw_line in lines:
        line = raw_line.rstrip()
        on_sale_line = bool(current and current["form"] in CAP_FORMS
                            and (pending[0] if pending else current["_last_text"]) in SALE_LINES)
        page_break = bool((pending or on_sale_line) and PAGE_BREAK_RE.match(line))
        if page_break or not line.strip():
            # A blank line or page break can fall between a label and its amount. Keep waiting,
            # but across a gap an amount must carry its dollar sign and is flagged.
            if pending and (pending[1] == "money" or on_sale_line):
                gap = True
            elif not page_break:
                pending = None
            continue

        low = line.lower()
        if "wage and income transcript" in low:
            header["transcript_type"] = "Wage and Income"
        elif "record of account" in low:
            header["transcript_type"] = "Record of Account"
        elif "account transcript" in low and not header["transcript_type"]:
            header["transcript_type"] = "Account"

        if K1_LINE_RE.match(line):
            ent = K1_ENTITY_RE.search(line)
            entity = ent.group(1).upper().replace("1120S", "1120-S") if ent else ""
            reopen = (current is not None and current["form"] == "K-1" and current.get("_k1_open")
                      and not any(isinstance(x, float) for x in current["values"].values()))
            if reopen:
                current["_k1_open"] = False       # same K-1, opened by its "Form 1065" line
            else:
                current = _new_record("K-1", f"{entity} Schedule K-1".strip(), fmap)
                records.append(current)
            if entity:
                current["values"].setdefault("entity_type", entity)
            pending = None
            continue

        m = form_header(line, known, pending)
        if m:
            desig = m.group("desig").upper()
            rest = m.group("rest").strip()
            territorial = desig in TERRITORIAL_W2
            if territorial:
                rest, desig = f"{desig} {rest}".strip(), "W-2"
            k1_entity = desig.replace("-", "") in {"1065", "1120S", "1041"}
            if "schedule k-1" in rest.lower() or desig == "K-1" or k1_entity:
                entity, desig = desig if desig != "K-1" else "", "K-1"
                rest = (f"{entity} {rest}").strip()
            if desig in known:
                current = _new_record(desig, rest, fmap)
                if desig == "K-1":
                    current["_k1_open"] = True
                    if k1_entity:
                        current["values"]["entity_type"] = entity.replace("1120S", "1120-S")
                if territorial:
                    current["flags"].append(note(
                        "Territorial wage statement. Confirm residency and whether these wages belong on the "
                        "U.S. return."))
                records.append(current)
                pending = None
                continue
            if INFO_RETURN_RE.match(desig):
                unknown_forms[desig] = unknown_forms.get(desig, 0) + 1
                current = _new_record(desig, rest, fmap)
                records.append(current)
                pending = None
                continue
            # On a Wage & Income transcript every block is an information return, so an
            # unfamiliar header opens its own record. Skipping it would pour its lines into
            # the previous record, which is how K-1 income once landed inside a Form 5498.
            if header["transcript_type"] in (None, "Wage and Income"):
                unknown_forms[desig] = unknown_forms.get(desig, 0) + 1
                current = _new_record(desig, rest, fmap)
                records.append(current)
                pending = None
                continue
            # Not an information return (e.g. "Form 1040" on a Record of Account).
            pending = None
            continue

        lm = LABEL_RE.match(line)
        if lm:
            gap = False
            label = lm.group("label").strip().rstrip(". ")
            value = re.sub(r"^\.+\s*", "", lm.group("value").strip())
            if value:
                seen_text.append(value)
            nl = _norm(label)

            if nl == "taxperiodrequested":
                header["tax_period"] = header["tax_period"] or tax_period([line])
                continue
            if nl == "requestdate":
                header["request_date"] = value
                continue
            if nl in {"tinprovided", "ssnprovided", "taxpayeridentificationnumber"}:
                header["ssn_last4"] = value[-4:] if value else None
                continue
            if current is None:
                continue

            # Party block markers. Set the section, then fall through so the
            # older layout still gets its pending-name behaviour from "Payer:".
            if not value:
                if nl in PAYER_MARKERS:
                    current["_section"] = "payer"
                elif nl in RECIPIENT_MARKERS:
                    current["_section"] = "recipient"

            if nl in PARTY_NAME | PARTY_NAME_CONT:
                labeled_seen = True
            if current["form"] == "W-2" and value:
                b12 = BOX12_RE.match(label)
                if b12:
                    fld = f"box12_{b12.group(1).upper()}"
                    current["raw"][label] = value
                    dyn_types.setdefault("W-2", {})[fld] = "money"
                    _set(current, fld, "money", value, label)
                    current["_last_text"] = None
                    pending = None
                    continue
            if nl in PARTY_NAME | PARTY_NAME_CONT | PARTY_TIN | PARTY_ADDRESS:
                current["raw"][label] = value
                current["_last_text"] = None
                pending = None
                sec = current.get("_section")
                if nl in PARTY_ADDRESS:
                    continue                    # never tabulated, never needed
                if nl in PARTY_NAME:
                    # Without a section marker, the payer block always prints first.
                    is_payer = sec == "payer" or (sec is None and not current.get("_payer_named"))
                    current["_name_is_payer"] = is_payer
                    if is_payer and value:
                        current["values"]["payer_name"] = sanitize(value)[0]
                        current["_payer_named"] = True
                    continue
                if nl in PARTY_NAME_CONT:
                    if current.get("_name_is_payer") and value:
                        current["values"]["payer_name"] = (
                            f'{current["values"].get("payer_name", "")} {sanitize(value)[0]}'.strip())
                    continue
                if nl in PARTY_TIN:
                    is_payer = sec == "payer" or (sec is None and not current["values"].get("payer_tin"))
                    if value:
                        key = "payer_tin" if is_payer else "recipient_tin"
                        current["values"].setdefault(key, value)
                    continue

            lookup = fmap["forms"].get(current["form"], fmap["common"])
            hit = lookup.get(nl)
            current["raw"][label] = value
            if not hit and value and nl not in fmap["ignored"]:
                tol = _tolerant(fmap, current["form"], nl)
                if tol and tol[1] == "money" and not CURRENCY_RE.search(value):
                    tol = None              # a near match only counts as money when it looks like money
                if tol:
                    hit = tol[:2]
                    approx[f"{current['form']} | {label}"] = f"{tol[0]} ({tol[2]})"

            if hit and hit[1] == "text" and _amount_not_words(label, value):
                hit = None                  # an amount where words belong: keep it and flag it
            if hit:
                field, vtype = hit
                if value:
                    _set(current, field, vtype, value, label)
                    if vtype == "text" and field not in ("payer_name", "payer_tin",
                                                         "recipient_tin", "account_number"):
                        current["_last_text"], current["_cont"] = field, 0
                    else:
                        current["_last_text"] = None
                    pending = ("payer_name", "text", label) if field == "payer_tin" else None
                else:
                    current["_last_text"] = None
                    pending = (field, vtype, label)
            else:
                current["_last_text"] = None
                pending = None
                if nl not in fmap["ignored"]:
                    key = f"{current['form']} | {label}"
                    unmapped[key] = unmapped.get(key, 0) + 1
                    unmapped_values.setdefault(key, []).append(value)
                    # Safety net: a dollar figure under a label we do not know is kept,
                    # surfaced, and flagged, never silently dropped. Only values with a
                    # "$" count, so share counts and account numbers do not trip it.
                    if value and "$" in value and to_money(value) is not None:
                        current["unmapped_money"].append((label, to_money(value)))
                    elif DOLLAR_RE.search(value):
                        current["unreadable_money"].append((label, value))
                    elif (CURRENCY_RE.search(value) and to_money(value) and not NOT_MONEY_RE.search(label)
                          and not (RATE_RE.search(label) and abs(to_money(value)) <= 100)):
                        current["unmapped_money"].append((label, to_money(value)))
                        current["no_sign"].append(abs(to_money(value)))
                    elif not value:
                        pending = ("__unmapped__", "money", label)
                else:
                    ignored_money.append(value)
            continue

        # Unlabeled line: either a value the extractor bumped onto its own line,
        # or a name or address line following "Payer:".
        if current is None:
            pending = None
            continue
        bare = line.strip()
        seen_text.append(bare)

        if pending is None and current.get("_last_text"):
            fld = current["_last_text"]
            # A dollar amount never belongs to the text above it. Left out here, it is reported.
            # Capitals are usually a name or address, but not under a line that settles the term or box.
            if ((on_sale_line or not (bare.isupper() or MONEY_RE.match(bare))) and ":" not in bare
                    and not DOLLAR_RE.search(bare)
                    and current.get("_cont", 0) < 6):
                safe, lost = sanitize(bare)
                if lost:
                    current["flags"].append(note(
                        "Transcript character could not be decoded in {}, shown as {}. Read the PDF for the "
                        "exact wording.", fld, LOST_GLYPH))
                if on_sale_line and not current.get("_cont"):
                    current["_first_line"][fld] = current["values"].get(fld, "")
                current["values"][fld] = f'{current["values"].get(fld, "")} {safe}'.strip()
                current["_cont"] = current.get("_cont", 0) + 1
                continue
            current["_last_text"] = None

        if pending and on_sale_line and not DOLLAR_RE.search(bare):
            field, vtype, plabel = pending      # the answer printed below its label
            if gap:
                current["flags"].append(note(
                    "The answer for '{}' was printed apart from its label. Confirm it on the PDF.", plabel))
            _set(current, field, vtype, bare, plabel)
            current["_last_text"], current["_cont"] = field, 0
            pending, gap = None, False
            continue
        if pending and gap and not DOLLAR_RE.search(bare):
            pending = None                  # across a gap, only a printed dollar amount counts
        if pending:
            field, vtype, plabel = pending
            if gap:
                current["flags"].append(note(
                    "The amount for '{}' was printed apart from its label. Confirm it on the PDF.", plabel))
            if vtype == "text" and field != "payer_name" and _amount_not_words(plabel, bare):
                field = "__unmapped__"
                key = f"{current['form']} | {plabel}"
                unmapped[key] = unmapped.get(key, 0) + 1
                unmapped_values.setdefault(key, []).append("")
            if field == "__unmapped__":
                if "$" in bare and to_money(bare) is not None:
                    current["unmapped_money"].append((plabel, to_money(bare)))
                    lst = unmapped_values.get(f"{current['form']} | {plabel}")
                    if lst and lst[-1] == "":
                        lst[-1] = "$NEXTLINE:" + bare
            elif vtype == "money" and (MONEY_RE.match(bare) or bare.startswith(("$", "-$", "($"))
                                       or re.fullmatch(r"\S*\d[.,]\d{2}\S?", bare)):
                _set(current, field, vtype, bare, plabel)
            elif vtype == "date" and to_date(bare):
                _set(current, field, vtype, bare, plabel)
            elif field == "payer_name" and not MONEY_RE.match(bare):
                current["values"].setdefault("payer_name", bare)
        elif "$" in bare and to_money(bare):
            current["unmapped_money"].append(("amount printed with no label", to_money(bare)))
        pending, gap = None, False

    year_m = re.search(r"(19|20)\d\d", str(header.get("tax_period") or ""))
    year = year_m.group(0) if year_m else ""
    for rec in records:
        _finalize(rec)
        if rec["form"] == "K-1" and year in ("2020", "2021"):
            pct = re.sub(r"[^\d.]", "", str(rec["values"].get("stock_percentage", "")))
            if pct and float(pct or 0) == 0 and "1120" in str(rec["values"].get("entity_type", "")):
                rec["flags"].append(note(
                    "IRS shows 0% stock ownership on this 1120-S K-1. This is a known IRS display error for "
                    "2020 and 2021; use the K-1 itself."))
    unread = [(r["form"], lbl, val) for r in records for lbl, val in r["unreadable_money"]]
    if unread:
        warnings.append(f"{len(unread)} amount(s) could not be read and are NOT in any total: "
                        + _first_few(f"{f} {lbl} {val!r}" for f, lbl, val in unread)
                        + ". Check the PDF. This usually means a poor scan.")
    audit = _account_for_dollars(lines, records, ignored_money, fmap["all_aliases"])
    if audit["missing"]:
        warnings.append(f"{len(audit['missing'])} dollar amount(s) printed on the transcript did not land "
                        "in any box and are NOT in any total: " + _first_few(audit["missing"])
                        + ". Check the PDF.")
    if len(records) >= 999:
        warnings.append("999 or more documents: the TDS limit. The transcript is probably truncated. "
                        "Request forms individually and run the tool on the folder.")
    if not records and header.get("transcript_type") == "Wage and Income":
        warnings.append("No information returns found on this transcript.")

    return {
        "header": header,
        "records": records,
        "unmapped_labels": sorted(unmapped.items(), key=lambda kv: -kv[1]),
        "unknown_forms": sorted(unknown_forms.items()),
        "approx_matches": sorted(approx.items()),
        "warnings": warnings,
        "dollar_audit": audit,
        "titles": fmap["titles"],
        "types": {k: {**v, **dyn_types.get(k, {})} for k, v in fmap["types"].items()},
        "unmapped_values": unmapped_values,
        "seen_text": seen_text,
        "layout": ("labeled party blocks (Name:, TIN:)" if labeled_seen
                   else "FIN layout (payer name printed under the FIN line)"),
    }


def _new_record(desig: str, rest: str, fmap: dict) -> dict:
    return {"form": desig, "form_title": rest or fmap["titles"].get(desig, ""),
            "raw": {}, "values": {}, "printed": {}, "flags": [], "unmapped_money": [],
            "repeated_money": [], "same_again": [], "unreadable_money": [],
            "no_sign": [],
            "_last_text": None, "_cont": 0, "_first_line": {}}


def _amount_not_words(label: str, value: str) -> bool:
    """A dollar amount, other than zero, under a label that should hold words."""
    return ("$" in value and not re.search("[A-Za-z]", value) and to_money(value) != 0
            and not NOT_MONEY_RE.search(label) and not RATE_RE.search(label))


def _first_few(items, n: int = 5) -> str:
    items = list(items)
    return "; ".join(items[:n]) + (f"; and {len(items) - n} more" if len(items) > n else "")


def _dollar_key(token: str):
    """Compare amounts by size. An unreadable one is compared as printed."""
    token = token.rstrip(".,")
    v = to_money(token.replace("$", "").replace("-", "").strip(), per_share=True)
    return round(v, 6) if v is not None else re.sub(r"\s", "", token)


def _account_for_dollars(lines: list[str], records: list[dict], ignored: list[str],
                         aliases: set[str]) -> dict:
    """Independent check on the parser: every nonzero dollar amount printed on the transcript
    must have landed somewhere. Works from the page, not from what the parser did with it."""
    printed: Counter = Counter()
    where: dict = {}
    for ln in lines:
        lm = LABEL_RE.match(ln)
        # Some labels contain a dollar figure of their own ("Direct Sales of $5,000 or More").
        known = lm and (_norm(lm.group("label")) in aliases or BOX12_RE.match(lm.group("label")))
        text = lm.group("value") if known else ln
        for tok in DOLLAR_RE.findall(text):
            k = _dollar_key(tok)
            if k:
                printed[k] += 1
                where.setdefault(k, sanitize(" ".join(ln.split())[:80])[0])
    placed: Counter = Counter()
    set_aside: Counter = Counter()
    for r in records:
        for name, v in r["values"].items():
            if name == r.get("_derived"):
                continue                    # calculated, not printed
            if isinstance(v, float) and v:
                placed[round(abs(v), 6)] += 1
            elif isinstance(v, str):
                placed.update(k for k in map(_dollar_key, DOLLAR_RE.findall(v)) if k)
        placed.update(round(abs(a), 6) for a in r["same_again"])
        set_aside.update(round(abs(a), 6) for _, a in r["unmapped_money"] if a)
        set_aside.subtract(round(a, 6) for a in r["no_sign"])     # no "$", so never in printed
        for _, raw in r["unreadable_money"]:
            set_aside.update(k for k in map(_dollar_key, DOLLAR_RE.findall(raw)) if k)
    for raw in ignored:
        placed.update(k for k in map(_dollar_key, DOLLAR_RE.findall(raw)) if k)
    left = printed - placed
    missing = left - set_aside
    return {"printed": sum(printed.values()),
            "placed": sum((printed - left).values()),
            "set_aside": sum((left - missing).values()),
            "missing": [where[k] for k, n in missing.items() for _ in range(n)]}


NO_CODE_RE = re.compile(r"\s*(?:$|not significant|not checked|none\b|n/?a\b|0+$)", re.I)


def _unclear(raw, known=frozenset()) -> bool:
    """Something is printed that is neither a blank, such as N/A, nor an answer this line can
    have. Each line passes its own answers: a yes means nothing on the term or box line."""
    s = _clean(raw)
    return not _is_blank(s) and s not in known


def _is_blank(s: str) -> bool:
    return s in {"box not checked", "nothing checked"} or bool(NO_CODE_RE.fullmatch(s))


def _answers(field: str, raw: str) -> bool:
    """True when the text is a complete answer for one of the four sale lines."""
    s = _clean(raw)
    if field == "term":
        return bool(TERM_LINE_RE.fullmatch(s))
    if field == "box_8949":
        return bool(classify_8949_prose(s)[0] or BOX_RE.fullmatch(s.upper()))
    return s in TRUE_TOKENS | NO_TOKENS or (field == "basis_reported" and s == "not reported")


def _stands_alone(field: str, first: str, whole: str) -> bool:
    """True when the first printed line is a complete answer and the text under it is not part of
    one, such as the first half of a wrapped label the tool does not know. Not when that text
    names another term or ordinary income: then the answer is in doubt."""
    if _answers(field, whole) or not _answers(field, first):
        return False
    return field != "term" or not any(w in _clean(whole) and w not in _clean(first)
                                      for w in ("short", "long", "ordinary"))


def _join_repeats(field: str, raw: str) -> str:
    """One answer from a line printed more than once: the same answer counts once, a blank gives
    way to an answer, and different answers are kept side by side so they are flagged."""
    parts = {_clean(p): p.strip() for p in reversed(raw.split(REPEAT.strip()))}
    yes_no = field in ("basis_reported", "noncovered")      # there, 0 and Not checked mean no
    stated = {k: p for k, p in parts.items()
              if not _is_blank(k) or (yes_no and (k in NO_TOKENS or re.fullmatch(r"0+", k)))}
    return " / ".join(reversed((stated or parts).values()))


def _unreadable(rec: dict, label: str, value: str) -> None:
    rec["unreadable_money"].append((label, sanitize(value)[0]))
    rec["flags"].append(note(
        "Could not read the amount for '{}', printed as {!r}. It is NOT in any total. Check the PDF.",
        label, sanitize(value)[0]))


def _set(rec: dict, field: str, vtype: str, value: str, label: str = "") -> None:
    if field in rec["values"]:
        # A label repeated inside one block is a second instance of the same
        # box, e.g. 1099-R prints "Distribution Code Value" twice and the
        # second reads "Not significant". First value wins, but a second dollar
        # amount is never dropped: it is set aside and flagged.
        if vtype != "money":
            v = sanitize(value)[0].strip()
            if (field in ("distribution_codes", "distribution_code_meaning") and not NO_CODE_RE.match(v)
                    and v.lower() not in str(rec["values"][field]).lower().split("; ")):
                rec["values"][field] = f'{rec["values"][field]}; {v}'
            elif rec["form"] in CAP_FORMS and field in SALE_LINES:
                rec["values"][field] = f'{rec["values"][field]}{REPEAT}{v}'
                rec["_first_line"].pop(field, None)
            return
        v = to_money(value, field in PER_SHARE_FIELDS)
        if v is None:
            if re.search(r"\d", value):
                _unreadable(rec, label or field, value)
        elif v and v == rec["values"][field]:
            rec["same_again"].append(v)
            rec["flags"].append(note(
                "'{}' (${:,.2f}) is printed twice for the same box. Counted once. Check the PDF.", label, v))
        elif v:
            rec["repeated_money"].append((label or field, v, rec["values"][field]))
        return
    if vtype == "money":
        v = to_money(value, field in PER_SHARE_FIELDS)
        if v is None:
            if not re.search(r"\d", value):
                # Words under a dollar label are an indicator, e.g. 1099-B
                # "Gross Proceeds: Net Proceeds" (box 6). Keep it as text.
                rec["values"].setdefault(f"{field}_text", sanitize(value)[0])
                return
            _unreadable(rec, label or field, value)
            return
        rec["values"][field] = v
        rec["printed"].setdefault(field, label)
        return
    rec["printed"].setdefault(field, label)
    if vtype == "date":
        rec["values"][field] = to_date(value) or value
    else:
        safe, lost = sanitize(value)
        rec["values"][field] = safe
        if lost:
            rec["flags"].append(note(
                "Transcript character could not be decoded in {}, shown as {}. Read the PDF for the exact "
                "wording.", field, LOST_GLYPH))


# --------------------------------------------------------------- finalization

def _finalize(rec: dict) -> None:
    v = rec["values"]
    rec["payer_name"] = (v.get("payer_name") or "UNIDENTIFIED PAYER").strip()
    rec["payer_tin"] = (v.get("payer_tin") or "").strip()

    if not rec["payer_tin"]:
        rec["flags"].append(note("Payer TIN not captured. Grouping falls back to payer name."))
    if "correct" in str(v.get("submission_type", "")).lower():
        rec["flags"].append(note("Corrected submission. Confirm it supersedes the original before filing."))
    if "amend" in str(v.get("submission_type", "")).lower():
        rec["flags"].append(note("Amended submission. Confirm which filing governs."))
    if rec["payer_tin"].endswith("*"):
        rec["flags"].append(note("IRS marks this payer TIN as invalid (asterisk). Confirm the payer."))
    for lbl, amt in rec.get("unmapped_money", []):
        if "withh" in lbl.lower():
            rec["flags"].append(note(
                "Possible withholding under an unrecognized label '{}' (${:,.2f}). Not in the withholding "
                "total. Check the PDF.", lbl, amt))
        else:
            rec["flags"].append(note(
                "Dollar amount under an unrecognized label '{}' (${:,.2f}). Not in any total. Check the PDF.",
                lbl, amt))
    for lbl, amt, first in rec["repeated_money"]:
        kept = f"${first:,.2f}" if isinstance(first, float) else "the first one"
        rec["flags"].append(note(
            "Two amounts are printed for the same box. The tool kept {}. The other, '{}' ${:,.2f}, is NOT in "
            "any total. Check the PDF.", kept, lbl, amt))
        rec["unmapped_money"].append((lbl, amt))
    if rec["form"] in ("3921", "3922"):
        rec["flags"].append(note(
            "Stock option or ESPP exercise. A later 1099-B for these shares often omits the compensation "
            "element from basis. Adjust basis before relying on the Capital Gains totals."))

    if rec["form"] == "1099-R":
        tnd = str(v.get("taxable_not_determined", "")).lower()
        if is_true(v.get("taxable_not_determined")) or "not determined" in tnd:
            rec["flags"].append(note("Taxable amount not determined. Basis must come from taxpayer records."))
        if v.get("taxable_amount") is None and v.get("gross_distribution") is not None:
            rec["flags"].append(note("Gross distribution reported with no taxable amount."))
        parts = "; ".join(str(v.get(k) or "") for k in ("distribution_codes", "distribution_code_meaning"))
        parts = [x.strip() for x in parts.split("; ") if x.strip()]
        codes = ", ".join(dict.fromkeys(x.upper() for x in parts if re.fullmatch(r"[0-9A-Za-z]{1,2}", x)))
        for k in ("distribution_codes", "distribution_code_meaning"):
            if "; " in str(v.get(k) or ""):
                rec["flags"].append(note("Two distribution codes are printed: {}. Consider both.", v[k]))
        if not codes and any("no known exception" in x.lower() for x in parts):
            rec["flags"].append(note(
                "Early distribution with no known exception. May trigger Form 5329 penalty analysis."))
        if any(c in codes for c in ("1", "2", "J", "S")):
            rec["flags"].append(note("Distribution code {} may trigger Form 5329 penalty analysis.", codes))
    if rec["form"] in ("1099-B", "1099-DA") and indicator_set(v.get("proceeds_from")):
        rec["flags"].append(note(
            "Proceeds-from box set ({}). Collectibles are taxed at up to 28% and QOF gains have special "
            "rules. Review.", v.get("proceeds_from")))
    if rec["form"] == "1099-DA":
        if indicator_set(v.get("aggregate_indicator")) or indicator_set(v.get("stablecoin_nft_count")):
            rec["flags"].append(note(
                "Aggregate reporting for qualifying stablecoins or specified NFTs. Per-sale detail is not on "
                "the transcript."))
        if indicator_set(v.get("units_transferred_in")) or indicator_set(v.get("transfer_in_date")):
            rec["flags"].append(note(
                "Units transferred in from another wallet or broker. Basis is likely missing or unreliable; "
                "taxpayer records required."))
    if rec["form"] == "1099-R" and (indicator_set(v.get("trump_account"))
                                    or indicator_set(v.get("earnings_excess"))):
        rec["flags"].append(note(
            "1099-R box 7c or 7d is set (Trump account or earnings on excess contributions). Review the 2026 "
            "coding before reporting."))
    if rec["form"] == "RRB-1099-R" and v.get("gross_distribution"):
        rec["flags"].append(note(
            "RRB-1099-R does not report a taxable amount. Compute it with the Simplified Method."))
    if rec["form"] == "1099-DA" and v.get("nft_creator_proceeds"):
        rec["flags"].append(note(
            "Proceeds from first sales of NFTs by their creator or minter. Often ordinary income, not capital "
            "gain. Review."))
    if rec["form"] in ("1099-B", "1099-DA") and v.get("bartering"):
        rec["flags"].append(note("Bartering income reported. Schedule C, not Form 8949."))
    if rec["form"] == "1099-K" and v.get("gross_amount"):
        rec["flags"].append(note("1099-K gross must reconcile to Schedule C receipts, not add to them."))
    if rec["form"] == "1099-G" and v.get("state_tax_refund"):
        rec["flags"].append(note("State refund taxable only if the prior year itemized. Check prior return."))
    if rec["form"] == "1099-C" and v.get("debt_discharged"):
        rec["flags"].append(note("Cancellation of debt. Test exclusions under IRC 108 and Form 982."))
    if rec["form"] == "1099-S" and v.get("gross_proceeds"):
        rec["flags"].append(note("Real estate sale. Confirm IRC 121 exclusion or report on Form 8949."))
    if rec["form"] == "1099-MISC" and v.get("other_income"):
        rec["flags"].append(note("1099-MISC other income. Confirm it is not disguised self-employment."))
    if rec["form"] == "W-2" and v.get("allocated_tips"):
        rec["flags"].append(note("Allocated tips present. Form 4137 if not otherwise reported."))

    # The current transcript prints total benefits paid, but the return uses net benefits.
    net = {"SSA-1099": "net_benefits", "RRB-1099": "net_sseb"}.get(rec["form"])
    if (net and v.get(net) is None and v.get("benefits_paid") is not None
            and not any(lbl.lower().startswith("net ") for lbl, _ in rec["unreadable_money"])):
        v[net] = round(v["benefits_paid"] - abs(v.get("benefits_repaid") or 0.0), 2)
        rec["_derived"] = net
        if v.get("benefits_repaid") is None:
            rec["flags"].append(note(
                "The transcript shows total benefits paid (${:,.2f}) and no repaid benefits the tool could "
                "read. The tool used that amount as net benefits. Confirm it against box 5 of Form {}.",
                v["benefits_paid"], rec["form"]))
    elif (net and v.get(net) is not None and v.get("benefits_paid") is not None
          and abs(v["benefits_paid"] - abs(v.get("benefits_repaid") or 0.0) - v[net]) > 0.005):
        rec["flags"].append(note(
            "Net benefits (${:,.2f}) do not equal benefits paid less benefits repaid on the transcript. The "
            "tool used the net. Confirm it against box 5 of Form {}.", v[net], rec["form"]))

    if rec["form"] not in CAP_FORMS:
        return

    for k in ("wash_sale", "accrued_market_discount", "fed_withheld"):
        v.setdefault(k, 0.0)
    rec["proceeds"] = v.get("proceeds")
    rec["cost_basis"] = v.get("cost_basis")
    rec["wash_sale"] = v.get("wash_sale") or 0.0
    rec["accrued_market_discount"] = v.get("accrued_market_discount") or 0.0
    rec["fed_withheld"] = v.get("fed_withheld") or 0.0
    rec["date_sold"] = v.get("date_sold")
    rec["date_acquired"] = v.get("date_acquired")
    rec["description"] = (v.get("description") or "").strip()
    rec["cusip"] = (v.get("cusip") or "").strip()

    for f, name in SALE_LINES.items():
        if REPEAT.strip() in str(v.get(f) or ""):
            v[f] = _join_repeats(f, v[f])
        first = rec["_first_line"].get(f)
        if first and _stands_alone(f, first, v[f]):
            rec["flags"].append(note(
                "Text under the '{}' line on the transcript could not be read: '{}'. The tool used '{}'. "
                "Confirm it.", name, v[f], first))
            v[f] = first

    said = _clean(v.get("basis_reported"))
    said_yes = said in TRUE_TOKENS
    said_no = said in NO_TOKENS | {"not reported"} or bool(re.fullmatch(r"0+", said))
    for name, raw, known in (("basis reported", v.get("basis_reported"), TRUE_TOKENS | NO_TOKENS | {"not reported"}),
                             ("noncovered security", v.get("noncovered"), TRUE_TOKENS | NO_TOKENS)):
        if _unclear(raw, known):
            rec["flags"].append(note(
                "The '{}' line on the transcript could not be read: '{}'. Confirm the box.", name, raw))
    basis_known = said_yes and not is_true(v.get("noncovered"))
    if said_yes and is_true(v.get("noncovered")):
        rec["flags"].append(note(
            "The transcript says both that basis was reported to the IRS and that the security is noncovered. "
            "Confirm the box."))
    assumed = False
    if not said_yes and not said_no and rec["cost_basis"] is not None and not is_true(v.get("noncovered")):
        # Not stated. A basis on the transcript usually came from the broker, so assume it was
        # reported, but say so. Not for a zero basis, nor for digital assets, where broker basis
        # reporting only starts with assets acquired in 2026.
        assumed = True
        basis_known = bool(rec["cost_basis"]) and rec["form"] != "1099-DA"

    term = term_src = None
    raw_term = v.get("term")
    tv = _clean(raw_term)
    both = "short" in tv and "long" in tv
    known = bool(TERM_LINE_RE.fullmatch(tv))
    ordinary = "ordinary" in tv and (known or both)
    unclear_ordinary = "ordinary" in tv and not ordinary
    if ordinary:
        rec["flags"].append(note(
            "The broker marked this sale as ordinary income. It may not belong on Form 8949. Review before "
            "using it."))
    if both:
        rec["flags"].append(note("The transcript gives both terms ({}). Confirm the holding period.", raw_term))
    elif known and "long" in tv:
        term, term_src = "LT", "transcript field"
    elif known and "short" in tv:
        term, term_src = "ST", "transcript field"
    elif not ordinary and _unclear(raw_term):
        rec["flags"].append(note("The term on the transcript could not be read: '{}'. Confirm it.", raw_term))

    raw_box = str(v.get("box_8949", ""))
    box, prose_term, prose_src = classify_8949_prose(raw_box)
    box_src = prose_src if box else None
    if box is None:
        bm = BOX_RE.fullmatch(_clean(raw_box).upper())
        if bm:
            box, box_src = bm.group(1), "transcript field"
        elif _unclear(raw_box):
            rec["flags"].append(note(
                "The Form 8949 box on the transcript could not be read: '{}'. Confirm it.", raw_box))
    stated = {"LT" if box in "DEFJKL" else "ST"} if box else set()
    stated |= {t for t in (term, prose_term) if t}
    if len(stated) > 1:
        rec["flags"].append(note(
            "The transcript disagrees with itself: term {}, Form 8949 box '{}'. Assign the term and box "
            "manually.", v.get("term") or "not stated", raw_box))
        term, term_src, box, box_src = "UNKNOWN", "transcript disagrees with itself", "?", "not determinable"
    elif (ordinary or both or unclear_ordinary) and not stated:
        term_src = ("both terms stated" if both else
                    "marked ordinary, term not stated" if ordinary else
                    "term on transcript could not be read")
        term, box, box_src = "UNKNOWN", "?", "not determinable"
    if term is None and prose_term:
        term, term_src = prose_term, "8949 checkbox prose on transcript"

    if term is None and box:
        term, term_src = ("LT" if box in "DEFJKL" else "ST"), f"derived from 8949 box {box}"
    if term is None:
        da, ds = rec["date_acquired"], rec["date_sold"]
        if isinstance(da, date) and isinstance(ds, date):
            term, term_src = ("LT" if is_long_term(da, ds) else "ST"), "derived from holding period"
        else:
            term, term_src = "UNKNOWN", "not determinable"
            rec["flags"].append(note("Term not stated and not derivable. Assign manually."))
    if box is None and term in {"ST", "LT"}:
        box = {"ST": "A" if basis_known else "B", "LT": "D" if basis_known else "E"}[term]
        box_src = "derived from basis-reported status"
        if assumed:
            box_src = "assumed, basis status not stated"
            rec["flags"].append(note(
                "The transcript does not say whether basis was reported to the IRS. The box assumes it {}. "
                "Confirm.", "was" if basis_known else "was not"))
    if box_src and not box_src.startswith(("derived", "assumed", "not")):
        if box in "ADGJ" and (is_true(v.get("noncovered")) or said_no):
            rec["flags"].append(note(
                "Box {} says basis was reported to the IRS, but another line on the transcript says it was "
                "not. Confirm the box.", box))
        elif box in "BEHK" and basis_known and said_yes:
            rec["flags"].append(note(
                "Box {} says basis was not reported to the IRS, but another line on the transcript says it "
                "was. Confirm the box.", box))
    if box is None:
        box, box_src = "?", "not determinable"
    if rec["form"] == "1099-DA" and box in DA_SHIFT:
        box, box_src = DA_SHIFT[box], f"{box_src}, digital asset box per 2025 Form 8949"

    rec["term"], rec["term_source"] = term, term_src
    rec["box_8949"], rec["box_source"] = box, box_src
    # A masked or missing TIN cannot identify a broker on its own; pair it with the name.
    tin = rec["payer_tin"]
    party = tin if tin and not any(c in tin.upper() for c in "X*") else f"{tin}~{rec['payer_name']}"
    rec["group_key"] = f"{party}|{term}|{box}"

    if rec["proceeds"] is None:
        rec["flags"].append(note("Proceeds missing."))
    if rec["cost_basis"] is None:
        rec["flags"].append(note(
            "Basis not reported. Taxpayer records required (Box B or E; H or K for digital assets)."))
    if rec["date_acquired"] == "VARIOUS" or rec["date_sold"] == "VARIOUS":
        rec["flags"].append(note("Date shown as VARIOUS."))
    if rec["date_acquired"] == "NOT PROVIDED":
        rec["flags"].append(note(
            "Date acquired not provided by the broker (00-00-0000). Holding period cannot be verified from "
            "the transcript."))
    if rec["wash_sale"]:
        rec["flags"].append(note("Wash sale loss disallowed. Form 8949 adjustment code W."))
    if rec["accrued_market_discount"]:
        rec["flags"].append(note("Accrued market discount present. Ordinary income, review before netting."))
    if rec["fed_withheld"]:
        rec["flags"].append(note("Federal withholding present. Carry to Form 1040."))
    if is_true(v.get("noncovered")):
        rec["flags"].append(note("Noncovered security."))
    if v.get("aggregate_profit") or v.get("profit_closed_contracts"):
        rec["flags"].append(note("Section 1256 fields present. Form 6781, not Form 8949."))

    p, c = rec["proceeds"], rec["cost_basis"]
    rec["realized"] = None if (p is None or c is None) else round(p - c, 2)
    rec["adjusted"] = None if rec["realized"] is None else round(rec["realized"] + rec["wash_sale"], 2)


if __name__ == "__main__":
    out = parse(Path(sys.argv[1]))
    out.pop("types", None)
    out.pop("titles", None)
    print(json.dumps(out, indent=2, default=str))
