"""Compile the CDISC ADaM Conformance Rules catalogue into executable spec checks.

The catalogue (an Excel file CDISC publishes to registered users) states each rule
in a regular plain-English form: a failure criterion plus a condition, e.g.
    "TRTxxA is not present"  when  "TRTxxAN is present".
This module matches each rule's text against a fixed set of templates and emits a
small JSON-able rule definition. Rules that need dataset values (most "populated"
and "one value per" rules) or that use phrasing no template covers are kept with
status "data" or "unsupported", so the report can show exactly what ran and what
did not. Nothing here guesses: an unrecognised sentence is never half-compiled.

The catalogue itself is not bundled; users point the tool at their own copy.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field

import openpyxl

from .ig import CATALOGUE_CLASSES, catalogue_subclasses, norm_ig_version

CATALOGUE_NAME = "CDISC ADaM Conformance Rules"


@dataclass
class Rule:
    id: str
    version: str
    ig: str
    classes: list[str]
    subclasses: list[str]
    text: str  # failure criterion
    condition: str
    cited: str
    variable: str
    status: str = "unsupported"  # spec | spec+sdtm | spec+ig | data | unsupported
    kind: str = ""
    params: dict = field(default_factory=dict)
    note: str = ""  # how an ambiguous sentence was read
    legacy: str = ""  # rule id before CDISC renumbered it (v4.0 and earlier); P21/PMDA ids follow it

    @property
    def ref(self) -> str:
        return f"ADCR-{self.id}"


# ---------------------------------------------------------------- text helpers

_VAR = r"\*?[A-Z][A-Za-z0-9]*\*?|\*[A-Z0-9]+[a-z]*[A-Z0-9]*"


def _vars(s: str) -> list[str]:
    """'AWLO, AWHI, AWTARGET, and AWTDIFF' -> ['AWLO', 'AWHI', 'AWTARGET', 'AWTDIFF']."""
    s = re.sub(r",?\s+(and|or)\s+", ",", s.strip())
    return [p.strip() for p in s.split(",") if p.strip()]


def _is_var(s: str) -> bool:
    s = re.sub(r"\{(xx|zz)-1\}", r"\1", s)  # TRT{xx-1}P: the previous period's variable
    return bool(re.fullmatch(r"\*?[A-Z][A-Za-z0-9]*|\*[A-Za-z0-9]+", s)) and any(c.isupper() for c in s)


def _values(s: str) -> tuple[list[str], bool]:
    """'Y, N, or null' -> (['Y', 'N'], True)."""
    parts = _vars(s.replace('"', ""))
    null_ok = any(p.lower() == "null" for p in parts)
    return [p for p in parts if p.lower() != "null"], null_ok


def _suffix_pat(phrase: str) -> str | None:
    """'Variable with a suffix of FL' -> '*FL'; 'Numeric variable with a suffix of DT' too."""
    m = re.fullmatch(r"(?:numeric )?variable with a suffix of ([A-Z]+)(?: is present)?", phrase.strip(), re.I)
    return f"*{m.group(1).upper()}" if m else None


def _present_condition(cond: str):
    """Parse a presence condition into a 'when' dict, or None if it is something else."""
    c = cond.strip().rstrip(".")
    if not c:
        return {"kind": "always"}
    m = re.fullmatch(r"(SDTM|ADaM)\.([A-Z]{2,8}) is present", c)
    if m:
        return {"kind": "sdtm_domain", "domain": m.group(2)} if m.group(1) == "SDTM" else None
    m = re.fullmatch(r"(SUPP[A-Z]{2})\.QNAM=([A-Z0-9]+) is present", c)
    if m:
        return {"kind": "suppqual", "domain": m.group(1), "qnam": m.group(2)}
    m = re.fullmatch(r"([A-Z]{2,4})\.([A-Z0-9]+) is present", c)
    if m:
        return {"kind": "sdtm_var", "domain": m.group(1), "var": m.group(2)}
    p = _suffix_pat(c)
    if p:
        return {"kind": "vars", "pats": [p], "mode": "any"}
    m = re.fullmatch(r"(?:At least one )?(\w+) is present(?: where| and) (xx|zz|y|w) is greater than (\d+)", c)
    if m:
        return {"kind": "vars", "pats": [m.group(1)], "mode": "any", "min": {m.group(2): int(m.group(3)) + 1}}
    m = re.fullmatch(r"(.+?) (?:is|are) present", c)
    if m:
        body = m.group(1)
        mode = "all" if " and " in body else "any"
        pats = _vars(body)
        if pats and all(_is_var(p) for p in pats):
            return {"kind": "vars", "pats": pats, "mode": mode}
    return None


# ---------------------------------------------------------------- templates
# Each returns (status, kind, params, note) or None when the sentence does not fit.

def _t_dataset(text, cond, var):
    if text == "ADSL dataset does not exist":
        return "spec", "dataset_exists", {"name": "ADSL"}, ""
    m = re.fullmatch(r'Dataset label is not "(.+)"', text)
    if m and re.fullmatch(r"Dataset is named (\w+)", cond):
        return "spec", "dataset_label", {"name": cond.split()[-1], "label": m.group(1)}, ""
    m = re.fullmatch(r"Dataset name is not (\w+)", text)
    mc = re.fullmatch(r'Dataset label is "(.+)"', cond)
    if m and mc:
        return "spec", "dataset_name_for_label", {"name": m.group(1), "label": mc.group(1)}, ""
    m = re.fullmatch(r'Dataset name does not start with "(\w+)"', text)
    if m and cond == "Dataset class is non-missing":
        return "spec", "dataset_prefix", {"prefix": m.group(1), "classed": True}, ""
    m = re.fullmatch(r'Dataset name starts with "(\w+)"', text)
    if m and cond == "Dataset class is missing":
        return "spec", "dataset_prefix", {"prefix": m.group(1), "classed": False}, ""
    return None


def _t_names(text, cond, var):
    m = re.fullmatch(r"The length of a variable name exceeds (\d+) characters", text)
    if m:
        return "spec", "name_length", {"max": int(m.group(1))}, ""
    if re.fullmatch(r"A variable name does not start with a letter \(A-Z\)", text):
        return "spec", "name_start", {}, ""
    if text.startswith("A variable name contains a character other than letters"):
        return "spec", "name_chars", {}, ""
    m = re.fullmatch(r"The length of a variable label is greater than (\d+) characters", text)
    if m:
        return "spec", "label_length", {"max": int(m.group(1))}, ""
    m = re.fullmatch(r"The length of a character value is greater than (\d+) characters", text)
    if m:
        return "spec", "char_length", {"max": int(m.group(1))}, "checked against the spec's Length"
    m = re.fullmatch(r"([A-Z]+) has more than (\d+) characters in length", text)
    if m and not cond:
        return "spec", "value_length", {"var": m.group(1), "max": int(m.group(2))}, \
            "checked against the values the spec lists (codelist or value-level where clauses)"
    return None


def _t_labels(text, cond, var):
    m = re.fullmatch(r'(\*?[A-Za-z0-9]+) does not contain "(.+)" in the label', text)
    if m and not cond:
        return "spec", "label_contains", {"pat": m.group(1), "text": m.group(2)}, ""
    if text == "Variables do not have identical labels" and "present in ADSL" in cond:
        return "spec", "same_as_adsl", {"attr": "label"}, ""
    if text == "Variables do not have identical formats" and "present in ADSL" in cond:
        return "spec", "same_as_adsl", {"attr": "format"}, ""
    if text == "Variables do not have identical labels" and "present in SDTM" in cond:
        return "spec+sdtm", "same_as_sdtm", {"attr": "label"}, ""
    if re.fullmatch(r"A variable in SDTM and a variable in ADaM with the same name do not have identical data types", text):
        return "spec+sdtm", "same_as_sdtm", {"attr": "type"}, ""
    if text == "Variable label does not match the standard label":
        return "spec+ig", "same_as_ig", {"attr": "label"}, ""
    if "ADaM IG" in text and "identical data types" in text:
        return "spec+ig", "same_as_ig", {"attr": "type", "within": "ADSL" if "ADSL" in text else ""}, ""
    return None


def _t_formats(text, cond, var):
    m = re.fullmatch(r"Variable does not have a (date|time|datetime) format", text)
    if m:
        mc = re.fullmatch(r"Numeric variable with a suffix of ([A-Z]+)(.*)", cond)
        if mc:
            excl = re.findall(r"\b([A-Z]{4,})\b", mc.group(2))
            excl_suffix = re.findall(r"suffix of ([A-Z]+)", mc.group(2))
            return "spec", "format_kind", {"pat": "*" + mc.group(1), "kind": m.group(1),
                                           "exclude": excl, "exclude_suffix": excl_suffix}, ""
    if text == "A variable is not a numeric variable" and var and var.startswith("*"):
        excl_suffix = re.findall(r"suffix of ([A-Z]+)", cond)
        if cond and not cond.startswith("Excluding"):
            return None
        return "spec", "numeric", {"pat": var.strip(), "exclude_suffix": excl_suffix,
                                   "exclude_sdtm": "SDTM" in cond}, ""
    return None


def _t_presence(text, cond, var):
    when = _present_condition(cond)
    if when is None:
        return None
    status = "spec" if when["kind"] in ("always", "vars") else "spec+sdtm"
    m = re.fullmatch(r"(\w+) is not present and (\w+) is not present", text)
    if m:
        return status, "present", {"targets": [m.group(1), m.group(2)], "when": when}, ""
    m = re.fullmatch(r"(.+?) (?:is|are) not present(?:, where .*)?", text)
    if m:
        body = m.group(1)
        if body.startswith("All of the following variable pairs"):
            pairs = re.findall(r"\((\w+), (\w+)\)", body)
            return status, "pairs_none_present", {"pairs": pairs, "when": when}, \
                "fails when no listed pair is fully present"
        if body.startswith(("A variable", "A  variable")):
            return None  # same-root phrasing, handled by _t_roots
        targets = _vars(body)
        if not all(_is_var(t) for t in targets):
            return None
        note = "" if len(targets) == 1 else f"read as: fails when none of {', '.join(targets)} is present"
        return status, "present", {"targets": targets, "when": when}, note
    m = re.fullmatch(r"Neither (\w+) or (\w+) are present", text)
    if m:
        return status, "present", {"targets": [m.group(1), m.group(2)], "when": when}, ""
    m = re.fullmatch(r"None of (.+?) are present(?:, where .*)?", text)
    if m:
        return status, "present", {"targets": _vars(m.group(1)), "when": when}, ""
    m = re.fullmatch(r"(.+?) is present", text)
    if m and when["kind"] == "always":
        targets = _vars(m.group(1).replace(" is present", ""))  # "AVAL is present or AVALC is present"
        if all(_is_var(t) for t in targets):
            return "spec", "prohibited", {"targets": targets}, ""
    return None


def _t_roots(text, cond, var):
    """Same-root pairs: '*FN present needs *FL', 'TR..PG..N needs the name without N'."""
    if re.fullmatch(r"A variable is not present that has a suffix of (\w+) and the same root as a variable with a suffix of (\w+)", text):
        need, have = re.findall(r"suffix of (\w+)", text)
        return "spec", "same_root", {"have": have, "need": need, "have_prefix": "", "have_contains": ""}, ""
    m = re.fullmatch(r"A\s+variable with the same root without a suffix of (\w+) is not present", text)
    mc = re.fullmatch(r"A variable with a prefix of (\w+), containing (\w+) and a suffix of (\w+) is present", cond)
    if m and mc:
        return "spec", "same_root", {"have": mc.group(3), "need": "", "have_prefix": mc.group(1),
                                     "have_contains": mc.group(2)}, ""
    m = re.fullmatch(r"A variable with a prefix of (\w+), a suffix of (\w+) and containing (?:a one-digit|either a one-digit or two-digit) number is present and a variable with the same root without a suffix of (\w+) is not present", text)
    if m:
        return "spec", "same_root", {"have": m.group(2), "need": "", "have_prefix": m.group(1),
                                     "have_contains": "#"}, ""
    m = re.fullmatch(r"A variable with a prefix of (\w+) and a suffix of a one-digit number is present and a variable with the same root with a suffix of (\w+) is not present", text)
    if m:
        return "spec", "same_root", {"have": "#", "need": m.group(2), "have_prefix": m.group(1),
                                     "have_contains": ""}, ""
    return None


def _t_values(text, cond, var):
    """Allowed values: checked against the codelist the spec attaches to the variable."""
    m = re.fullmatch(r"(\w+) is not equal to (.+? or null)", text)
    if m and not cond and _is_var(m.group(1)):
        vals, null_ok = _values(m.group(2))
        return "spec", "allowed_values", {"pat": m.group(1), "values": vals, "null_ok": null_ok}, ""
    m = re.fullmatch(r"Value is not (.+)", text)
    if m:
        vals, null_ok = _values(m.group(1))
        mc = re.fullmatch(r"(\w+) is present", cond)
        pat = mc.group(1) if mc else _suffix_pat(cond)
        if pat and vals:
            return "spec", "allowed_values", {"pat": pat, "values": vals, "null_ok": null_ok}, ""
    m = re.fullmatch(r"A variable has a value that is not (.+)", text)
    if m and _suffix_pat(cond):
        vals, null_ok = _values(m.group(1))
        return "spec", "allowed_values", {"pat": _suffix_pat(cond), "values": vals, "null_ok": null_ok}, ""
    m = re.fullmatch(r"A variable with a suffix of (\w+) has a value that is not\s+(.+)", text)
    if m and re.match(r"Variable with a suffix of (\w+) is present and a variable with the same root", cond):
        vals, null_ok = _values(m.group(2))
        have = re.match(r"Variable with a suffix of (\w+)", cond).group(1)
        return "spec", "allowed_values", {"pat": "*" + m.group(1), "values": vals, "null_ok": null_ok,
                                          "root_has": have}, ""
    m = re.fullmatch(r"(SRCDOM) has a value that is not an SDTM domain name(, ADaM dataset name)?,? or null", text)
    if m:
        return "spec+sdtm", "srcdom", {"adam_ok": bool(m.group(2))}, ""
    m = re.fullmatch(r"(\w+) is equal to (\w+)", text)
    if m and not cond and _is_var(m.group(1)):
        return "spec", "forbidden_value", {"pat": m.group(1), "values": [m.group(2)]}, ""
    m = re.fullmatch(r"Value that is not within Controlled Terminology for (\w+)", text)
    if m and m.group(1) in ADAM_CT and _suffix_pat(cond):
        return "spec", "allowed_values", {"pat": _suffix_pat(cond), "values": ADAM_CT[m.group(1)],
                                          "null_ok": True}, f"values of ADaM CT codelist {m.group(1)}"
    if text == "PARAMCD starts with a character other than a letter":
        return "spec", "value_pattern", {"var": "PARAMCD", "regex": r"[A-Za-z].*"}, \
            "checked against the values the spec lists"
    if text == "PARAMCD has characters that are not letters, digits, and underscores":
        return "spec", "value_pattern", {"var": "PARAMCD", "regex": r"[A-Za-z0-9_]*"}, \
            "checked against the values the spec lists"
    return None


# Small, stable ADaM CT codelists that some rules reference by name.
ADAM_CT = {"DATEFL": ["D", "M", "Y"], "TIMEFL": ["H", "M", "S"]}


TEMPLATES = (_t_dataset, _t_names, _t_labels, _t_formats, _t_roots, _t_values, _t_presence)

# Phrases that only make sense with dataset values.
_DATA_HINT = re.compile(
    r"populated|more than one|one-to-one|for a given|within a|on a given record|greater than|"
    r"less than|equal to the value|values are different|is not equal to (?!.+ or null$)|"
    r"not a value of|not present in SDTM\.|at least one record|first|last|duplicate|value of zero|"
    r"values of|does not equal|identical values", re.I)


def compile_row(row: dict) -> Rule:
    text = (row.get("Rule (Failure Criteria)") or row.get("Natural Language Rule (Failure Criteria)") or "").strip()
    text = re.sub(r"\s+", " ", text)
    cond = re.sub(r"\s+", " ", (row.get("Condition (Failure)") or "").strip())
    var = (row.get("Variable or Item") or "").strip()
    classes = sorted({c for part in (row.get("Class") or "").split(";")
                      for c in CATALOGUE_CLASSES.get(part.strip().upper(), set())})
    rule = Rule(
        id=str(row.get("Rule ID")).split(".")[0], version=str(row.get("Rule ID Version (represents any change to the rule)") or ""),
        ig=norm_ig_version(row.get("Rule Set (Generally IG Version, OCCDS v1.0, ADNCA v1.0)")),
        classes=classes, subclasses=sorted(catalogue_subclasses(row.get("Subclass") or "")),
        text=text, condition=cond,
        cited=f"{row.get('Implementation Guide (Cited document)') or ''} §{row.get('Cited Section') or ''}".strip(),
        variable=var,
    )
    m = re.search(r"Legacy rule ID (\d+)", str(row.get("Release Notes") or ""))
    if m:
        rule.legacy = m.group(1)
    for t in TEMPLATES:
        out = t(text, cond, var)
        if out:
            rule.status, rule.kind, rule.params, rule.note = out
            _implicit_condition(rule)
            return rule
    from .datarules import compile_data
    d = compile_data(text, cond, var)
    if d:
        rule.status = "data"
        rule.kind, rule.params, rule.note = d
        return rule
    rule.status = "data" if _DATA_HINT.search(text + " " + cond) else "unsupported"
    return rule


def _implicit_condition(rule: Rule) -> None:
    """Some rules keep part of their condition in the Variable column only. Rule 764:
    'TRTAGy is not present' when 'TRTA is present', Variable 'TRTPGy' - the cited IG
    text says TRTAGy is required when TRTPGy *and* TRTA are present. Without the
    extra condition every dataset with TRTA would fail."""
    if rule.kind != "present" or rule.params["when"]["kind"] != "vars":
        return
    when = rule.params["when"]
    known = set(rule.params["targets"]) | set(when["pats"])
    extra = [re.sub(r"\s.*", "", v.strip()) for v in rule.variable.split(";")]
    extra = [v for v in extra if v and _is_var(v) and v not in known and "." not in v]
    if extra:
        when["pats"] = extra + when["pats"]
        when["mode"] = "all"
        rule.note = (rule.note + "; " if rule.note else "") + \
            f"also requires {', '.join(extra)} (named in the rule's Variable column and cited IG text)"


def load_catalogue(path: str) -> list[Rule]:
    """Read the catalogue workbook (or a JSON produced by save_compiled)."""
    if path.lower().endswith(".json"):
        return [Rule(**r) for r in json.load(open(path))["rules"]]
    wb = openpyxl.load_workbook(path, read_only=True)
    if "Rules Catalogue" not in wb.sheetnames:
        raise ValueError(f"{path}: no 'Rules Catalogue' sheet; is this the CDISC ADaM Conformance Rules workbook?")
    rows = list(wb["Rules Catalogue"].iter_rows(values_only=True))
    hdr_i = next(i for i, r in enumerate(rows) if r and r[0] == "Rule ID")
    headers = [str(h).strip() if h else "" for h in rows[hdr_i]]
    rules = []
    for r in rows[hdr_i + 1:]:
        if r and r[0] is not None:
            rules.append(compile_row(dict(zip(headers, r))))
    return rules


def save_compiled(rules: list[Rule], path: str, source: str) -> None:
    json.dump({"source": source, "rules": [asdict(r) for r in rules]}, open(path, "w"), indent=1)
