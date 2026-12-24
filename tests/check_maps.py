"""
Consistency check for the reference maps. Run before deploying an update:

    python tests/check_maps.py

Fails (exit 1) when:
  - two different fields on one form share a label after normalization, so which one
    wins would depend on file order
  - an Income Summary row points at a form or field the field map does not define,
    which would make that row silently read zero
  - a Return Match check (reconciliation.yaml) points at a W&I form or field the field
    map does not define, or at a return line key return_map.yaml does not define, or
    uses an unknown risk or severity
  - one return transcript label maps to two keys in the same section of return_map.yaml
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from transcript_parse import _norm  # noqa: E402


def main() -> int:
    fm = yaml.safe_load((ROOT / "reference" / "field_map.yaml").read_text(encoding="utf-8"))
    ru = yaml.safe_load((ROOT / "reference" / "income_rollup.yaml").read_text(encoding="utf-8"))
    problems = []

    def walk(section_owner, sections):
        seen = {}
        for vtype in ("money", "date", "text"):
            for field, aliases in (sections.get(vtype) or {}).items():
                for a in aliases:
                    n = _norm(a)
                    if n in seen and seen[n] != field:
                        problems.append(f"{section_owner}: label '{a}' maps to both "
                                        f"'{seen[n]}' and '{field}'")
                    seen[n] = field
        return seen

    walk("common", fm["common"])
    fields = {}
    for form, spec in fm["forms"].items():
        walk(str(form), spec)
        fields[str(form)] = {f for vt in ("money", "date", "text") for f in (spec.get(vt) or {})}

    for sec in ru["sections"]:
        for row in sec["rows"]:
            for form, field in row.get("sources") or []:
                if form == "__ANY__":
                    if not any(field in v for v in fields.values()):
                        problems.append(f"Income Summary '{row['label']}': no form defines '{field}'")
                    continue
                if field.startswith("box12_") and form == "W-2":
                    continue
                if str(form) not in fields:
                    problems.append(f"Income Summary '{row['label']}': unknown form {form}")
                elif field not in fields[str(form)]:
                    problems.append(f"Income Summary '{row['label']}': {form} has no field '{field}'")

    common = {f for vt in ("money", "date", "text") for f in (fm["common"].get(vt) or {})}
    rm = yaml.safe_load((ROOT / "reference" / "return_map.yaml").read_text(encoding="utf-8"))
    ret_keys = set()
    for section, keys in rm.items():
        seen = {}
        for key, aliases in (keys or {}).items():
            ret_keys.add(key)
            for a in aliases:
                n = _norm(a)
                if n in seen and seen[n] != key:
                    problems.append(f"return_map {section}: label '{a}' maps to both '{seen[n]}' and '{key}'")
                seen[n] = key
    rc = yaml.safe_load((ROOT / "reference" / "reconciliation.yaml").read_text(encoding="utf-8"))
    ids = set()
    for chk in rc["checks"]:
        cid = chk.get("id", "?")
        if cid in ids:
            problems.append(f"Return Match: duplicate check id '{cid}'")
        ids.add(cid)
        for m in (chk.get("members") or []):
            if m not in ids or m == cid:
                problems.append(f"Return Match '{cid}': member '{m}' must be a check listed above it")
        if (chk.get("risk") == "combined") != bool(chk.get("members")):
            problems.append(f"Return Match '{cid}': a combined check needs members, and only it has them")
        if chk.get("distributions") and chk["distributions"] not in {c.get("id") for c in rc["checks"]}:
            problems.append(f"Return Match '{cid}': no check called '{chk['distributions']}'")
        if chk.get("risk") not in ("return_lower", "return_higher", "either", "presence", "combined"):
            problems.append(f"Return Match '{cid}': unknown risk {chk.get('risk')!r}")
        if chk.get("severity") not in ("high", "review"):
            problems.append(f"Return Match '{cid}': unknown severity {chk.get('severity')!r}")
        for form, field in chk.get("irs") or []:
            form = str(form)
            if form == "__ANY__":
                if field not in common and not any(field in v for v in fields.values()):
                    problems.append(f"Return Match '{cid}': no form defines '{field}'")
            elif form not in fields:
                problems.append(f"Return Match '{cid}': unknown form {form}")
            elif field not in fields[form] and field not in common:
                problems.append(f"Return Match '{cid}': {form} has no field '{field}'")
        for key in (chk.get("ret") or []) + (chk.get("ret_alt") or []):
            if key not in ret_keys:
                problems.append(f"Return Match '{cid}': return_map.yaml has no key '{key}'")

    n_alias = sum(len(a) for spec in fm["forms"].values() for vt in ("money", "date", "text")
                  for a in (spec.get(vt) or {}).values())
    print(f"forms: {len(fm['forms'])}   labels: {n_alias}   summary rows: "
          f"{sum(len(s['rows']) for s in ru['sections'])}   return checks: {len(rc['checks'])}   "
          f"return line keys: {len(ret_keys)}")
    for p in problems:
        print("  PROBLEM:", p)
    print("maps OK" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
