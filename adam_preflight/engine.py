"""Run compiled catalogue rules and built-in checks against a spec."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .catalogue import Rule
from .ig import FIXED_LABEL_VARS
from .model import Dataset, Spec, Variable
from .patterns import has_placeholder, instantiate, matches

SEVERITY_ORDER = {"Error": 0, "Warning": 1, "Notice": 2}


@dataclass
class Finding:
    rule: str  # ADCR-23, SPC-I01 ...
    source: str  # catalogue name + version, or "Built-in"
    severity: str  # Error | Warning | Notice
    dataset: str
    variable: str
    message: str
    rule_text: str = ""
    cited: str = ""
    location: str = ""
    topic: str = ""  # presence | label | type | values: lets duplicate findings from two sources collapse
    regulators: str = ""  # e.g. "PMDA AD0005 (Error)": how a regulator's validation rates the same problem


@dataclass
class Coverage:
    rule: Rule
    outcome: str  # ran | skipped | data | unsupported
    reason: str = ""
    datasets: int = 0
    findings: int = 0
    unverifiable: int = 0  # variables the rule applied to but the spec gives no values for


@dataclass
class Result:
    spec: Spec
    ig: str
    findings: list[Finding] = field(default_factory=list)
    coverage: list[Coverage] = field(default_factory=list)
    catalogue: str = ""
    nonstandard: dict[str, list[str]] = field(default_factory=dict)  # dataset -> variables not in the IG
    ct: str = ""  # CT package label when terminology was checked
    define_version: str = ""  # "2.0" / "2.1" when the input was a define.xml
    pmda: str = ""  # PMDA rules label when findings carry PMDA severities
    datasets_checked: list[str] = field(default_factory=list)
    data_mode: bool = False  # datasets were given: data rules run in the dataset stage
    schema_valid: bool | None = None


class Skip(Exception):
    """The rule applies but the inputs needed to check it were not given."""


# ---------------------------------------------------------------- applicability

def applies(rule: Rule, ds: Dataset) -> bool:
    cls = set(rule.classes)
    if "ALL" in cls:
        ok = True
    elif ds.adam_class in cls:
        ok = True
    else:
        md = "MEDICAL DEVICE" in ds.raw_class.upper()
        ok = md and ((ds.adam_class == "BDS" and "MD-BDS" in cls) or (ds.adam_class == "OCCDS" and "MD-OCCDS" in cls))
    if not ok:
        return False
    if rule.subclasses:
        return ds.subclass in rule.subclasses
    return True


# ---------------------------------------------------------------- helpers

def _present(ds: Dataset, pat: str) -> bool:
    if has_placeholder(pat):
        return bool(matches(pat, ds.variables))
    return pat in ds.variables


def _triggers(when: dict, ds: Dataset, spec: Spec) -> list[tuple[dict, str]]:
    """Each way the condition holds, as (captured placeholders, human reason)."""
    k = when["kind"]
    if k == "always":
        return [({}, "")]
    if k == "vars":
        pats = when["pats"]
        found = []
        if when["mode"] == "any":
            for p in pats:
                found += [(caps, f"{n} is present") for n, caps in matches(p, ds.variables)]
        else:
            for n, caps in matches(pats[0], ds.variables):
                others = [instantiate(p, caps) for p in pats[1:]]
                if all(_present(ds, o) for o in others):
                    found.append((caps, f"{', '.join([n] + others)} are present"))
        floor = when.get("min", {})
        return [(c, r) for c, r in found if all(int(c.get(key, "99")) >= lo for key, lo in floor.items())]
    if spec.sdtm is None:
        raise Skip("needs SDTM metadata (--sdtm-define)")
    if k == "sdtm_domain":
        return [({}, f"SDTM {when['domain']} exists")] if when["domain"] in spec.sdtm else []
    if k == "sdtm_var":
        dom = spec.sdtm.get(when["domain"], {})
        return [({}, f"{when['domain']}.{when['var']} exists in SDTM")] if when["var"] in dom else []
    raise Skip("needs SUPPQUAL QNAM values, which define.xml value-level metadata does not always carry")


def _values_of(spec: Spec, ds: Dataset, var: str) -> set[str] | None:
    """Values the spec lists for a variable: its codelists plus where-clause values."""
    v = ds.variables.get(var)
    vals: set[str] = set()
    if v is not None:
        av = spec.allowed_values(v)
        if av:
            vals |= av[0]
    for vl in spec.value_level:
        if vl.dataset == ds.name:
            for w in vl.where:
                if w.variable == var and w.comparator in ("EQ", "IN"):
                    vals.update(w.values)
    return vals or None


_FMT = {
    "date": r"(DATE|E8601DA|IS8601DA|B8601DA|YYMMDD|MMDDYY|DDMMYY|WORDDATE|WEEKDATE|MONYY|NLDATE|YYMMN|DAY)",
    "time": r"(TIME|TOD|E8601TM|IS8601TM|B8601TM|HHMM|HOUR|MMSS)",
    "datetime": r"(DATETIME|E8601DT|IS8601DT|B8601DT|DTDATE|NLDATM|DATEAMPM)",
}


def _format_is(fmt: str, kind: str) -> bool:
    name = re.sub(r"[\d.]+$", "", fmt.strip().upper().lstrip("$"))
    return bool(re.fullmatch(_FMT[kind], name))


def _norm_fmt(f: str) -> str:
    return f.strip().upper().rstrip(".")


def _char_class(t: str) -> str:
    t = (t or "").lower()
    return "num" if t in ("integer", "float", "numeric", "double") else ("char" if t else "")


# ---------------------------------------------------------------- rule kinds
# Each yields (dataset, variable, message, location) for every failure.

def k_present(rule, spec, ds):
    p = rule.params
    for caps, why in _triggers(p["when"], ds, spec):
        targets = [instantiate(t, caps) for t in p["targets"]]
        if not any(_present(ds, t) for t in targets):
            names = " / ".join(targets)
            yield ds.name, targets[0] if len(targets) == 1 else "", \
                f"{names} is missing" + (f" although {why}" if why else ""), ds.row


def k_prohibited(rule, spec, ds):
    for t in rule.params["targets"]:
        for n, _ in (matches(t, ds.variables) if has_placeholder(t) else [(t, {})] if t in ds.variables else []):
            yield ds.name, n, f"{n} is in a {ds.adam_class} dataset, where the IG does not allow it", ds.variables[n].row


def k_pairs_none_present(rule, spec, ds):
    for caps, why in _triggers(rule.params["when"], ds, spec):
        if not any(_present(ds, a) and _present(ds, b) for a, b in rule.params["pairs"]):
            yield ds.name, "", f"{why}, but none of the analysis/baseline pairs a shift needs is present", ds.row


def k_same_root(rule, spec, ds):
    p = rule.params
    have, need, prefix, contains = p["have"], p["need"], p["have_prefix"], p["have_contains"]
    for n, v in ds.variables.items():
        if prefix and not n.startswith(prefix):
            continue
        if have == "#":
            if not re.fullmatch(re.escape(prefix) + r"\d{1,2}", n):
                continue
            root = n
        else:
            if not n.endswith(have) or len(n) == len(have):
                continue
            root = n[: -len(have)]
            middle = root[len(prefix):]
            if contains == "#" and not re.fullmatch(r"\d{1,2}", middle):
                continue
            if contains and contains != "#" and contains not in middle:
                continue
        target = root + need
        if target != n and target not in ds.variables:
            yield ds.name, n, f"{n} is in the spec but {target} is not", v.row


def k_allowed_values(rule, spec, ds, cov):
    p = rule.params
    allowed = set(p["values"])
    for n, _ in matches(p["pat"], ds.variables):
        if p.get("root_has"):
            root = n[: -len(p["pat"].lstrip("*"))]
            if root + p["root_has"] not in ds.variables:
                continue
        var = ds.variables[n]
        av = spec.allowed_values(var)
        ok = " or ".join(p["values"] + (["null"] if p["null_ok"] else []))
        if av is None:
            cov.unverifiable += 1
            yield ds.name, n, f"no codelist, so the rule that {n} may only be {ok} cannot be checked; attach one", var.row, "Warning"
            continue
        extra = sorted(av[0] - allowed)
        if extra:
            yield ds.name, n, f"codelist {var.codelist or '(value level)'} allows {', '.join(extra)}; {n} may only be {ok}", var.row
        missing = sorted(allowed - av[0])
        if not p["null_ok"] and missing and av[1] and not extra:
            # e.g. RANDFL with a Y-only codelist: null is not allowed, so every subject
            # outside the population needs N, which the codelist does not offer
            yield ds.name, n, f"codelist {var.codelist} has no {', '.join(missing)}; {n} cannot be null, so subjects outside " \
                f"the flag need {', '.join(missing)}", var.row, "Warning"


def k_forbidden_value(rule, spec, ds, cov):
    for n, _ in matches(rule.params["pat"], ds.variables):
        var = ds.variables[n]
        av = spec.allowed_values(var)
        if av is None:
            cov.unverifiable += 1
            yield ds.name, n, f"no codelist, so the rule that {n} must never be {' or '.join(rule.params['values'])} " \
                "cannot be checked; attach one", var.row, "Warning"
            continue
        bad = sorted(av[0] & set(rule.params["values"]))
        if bad:
            yield ds.name, n, f"codelist {var.codelist} allows {', '.join(bad)}, which {n} must never take (use null instead)", var.row


def k_value_check(rule, spec, ds, cov):
    p = rule.params
    if p["var"] not in ds.variables:
        return
    vals = _values_of(spec, ds, p["var"])
    if vals is None:
        cov.unverifiable += 1
        return
    var = ds.variables[p["var"]]
    if rule.kind == "value_length":
        bad = sorted(v for v in vals if len(v) > p["max"])
        why = f"longer than {p['max']} characters"
    else:
        bad = sorted(v for v in vals if not re.fullmatch(p["regex"], v))
        why = "with characters the IG does not allow"
    if bad:
        yield ds.name, p["var"], f"{p['var']} values {why}: {', '.join(bad[:10])}", var.row


def k_label_contains(rule, spec, ds):
    p = rule.params
    fixed = {n for pat in FIXED_LABEL_VARS for n, _ in matches(pat, ds.variables)}
    for n, _ in matches(p["pat"], ds.variables):
        if n in fixed:
            continue
        v = ds.variables[n]
        if p["text"].lower() not in v.label.lower():
            yield ds.name, n, f'label "{v.label}" does not contain "{p["text"]}"', v.row


def k_format_kind(rule, spec, ds):
    p = rule.params
    for n, _ in matches(p["pat"], ds.variables):
        v = ds.variables[n]
        if not v.is_numeric or n in p["exclude"] or any(n.endswith(s) for s in p["exclude_suffix"]):
            continue
        if not v.format:
            yield ds.name, n, f"numeric {n} has no display format; expected a {p['kind']} format", v.row
        elif not _format_is(v.format, p["kind"]):
            yield ds.name, n, f"format {v.format} is not a {p['kind']} format", v.row


def k_numeric(rule, spec, ds):
    p = rule.params
    for n, _ in matches(p["pat"], ds.variables):
        v = ds.variables[n]
        if any(n.endswith(s) for s in p["exclude_suffix"]) or not v.data_type:
            continue
        if not v.is_numeric:
            yield ds.name, n, f"{n} is {v.data_type}; the IG requires a numeric variable", v.row


def k_same_as_adsl(rule, spec, ds):
    adsl = spec.datasets.get("ADSL")
    if adsl is None or ds.name == "ADSL":
        return
    attr = rule.params["attr"]
    for n, v in ds.variables.items():
        a = adsl.variables.get(n)
        if a is None or n in ("STUDYID", "USUBJID"):
            continue
        mine, theirs = getattr(v, attr), getattr(a, attr)
        if attr == "format":
            mine, theirs = _norm_fmt(mine), _norm_fmt(theirs)
        if mine.strip() != theirs.strip():
            yield ds.name, n, f'{attr} "{getattr(v, attr)}" differs from ADSL.{n} "{getattr(a, attr)}"', v.row


def _sdtm_source(spec: Spec, v: Variable):
    """The SDTM variable an ADaM variable with the same name copies, when unambiguous."""
    m = re.match(r"^([A-Z]{2,8})\.([A-Z0-9]+)", v.predecessor.strip().upper())
    if m and m.group(2) == v.name and m.group(1) in spec.sdtm:
        return spec.sdtm[m.group(1)].get(v.name)
    cands = [d[v.name] for d in spec.sdtm.values() if v.name in d]
    if not cands:
        return None
    labels = {c.label for c in cands}
    return cands[0] if len(labels) == 1 else None


def k_same_as_sdtm(rule, spec, ds):
    if spec.sdtm is None:
        raise Skip("needs SDTM metadata (--sdtm-define)")
    attr = rule.params["attr"]
    for n, v in ds.variables.items():
        src = _sdtm_source(spec, v)
        if src is None:
            continue
        if attr == "label" and v.label.strip() != src.label.strip():
            yield ds.name, n, f'label "{v.label}" differs from SDTM {src.domain}.{n} "{src.label}"', v.row
        if attr == "type" and _char_class(v.data_type) and _char_class(src.data_type) \
                and _char_class(v.data_type) != _char_class(src.data_type):
            yield ds.name, n, f"type {v.data_type} differs from SDTM {src.domain}.{n} ({src.data_type})", v.row


def k_same_as_ig(rule, spec, ds, cov):
    from .standards import lookup, standard_variables  # late import: standards imports model only
    std = standard_variables(rule.ig, ds)
    if not std:
        return
    if rule.params.get("within") and ds.name != rule.params["within"]:
        return
    attr = rule.params["attr"]
    for n, v in ds.variables.items():
        hit = lookup(std, n)
        if hit is None:
            continue
        ig_name, meta, _ = hit
        if attr == "label" and not has_placeholder(ig_name) and v.label and " ".join(v.label.split()) != meta["label"]:
            yield ds.name, n, f'label "{v.label}" is not the standard label "{meta["label"]}"', v.row
        if attr == "type" and v.data_type and meta.get("type") in ("Char", "Num") \
                and ("Num" if v.is_numeric else "Char") != meta["type"]:
            yield ds.name, n, f"{n} is {v.data_type}; the IG defines it as {meta['type']}", v.row


def k_srcdom(rule, spec, ds, cov):
    if spec.sdtm is None:
        raise Skip("needs SDTM metadata (--sdtm-define)")
    if "SRCDOM" not in ds.variables:
        return
    vals = _values_of(spec, ds, "SRCDOM")
    if vals is None:
        cov.unverifiable += 1
        return
    ok = set(spec.sdtm) | (set(spec.datasets) if rule.params["adam_ok"] else set())
    bad = sorted(vals - ok)
    if bad:
        yield ds.name, "SRCDOM", f"SRCDOM lists {', '.join(bad)}, which is not a known domain or dataset", ds.variables["SRCDOM"].row


def k_names(rule, spec, ds):
    k, mx = rule.kind, rule.params.get("max")
    for n, v in ds.variables.items():
        if k == "name_length" and len(n) > mx:
            yield ds.name, n, f"name is {len(n)} characters (max {mx})", v.row
        elif k == "name_start" and not n[:1].isalpha():
            yield ds.name, n, "name does not start with a letter", v.row
        elif k == "name_chars" and not re.fullmatch(r"[A-Z0-9_]+", n):
            yield ds.name, n, "name has characters other than A-Z, 0-9 and _", v.row
        elif k == "label_length" and len(v.label) > mx:
            yield ds.name, n, f"label is {len(v.label)} characters (max {mx})", v.row
        elif k == "char_length" and v.is_character and v.length and v.length > mx:
            yield ds.name, n, f"character length {v.length} exceeds {mx}", v.row


# Dataset-level rules run once per spec, not per dataset.
def k_dataset(rule, spec):
    p, k = rule.params, rule.kind
    if k == "dataset_exists" and p["name"] not in spec.datasets:
        yield p["name"], "", f"the spec has no {p['name']} dataset", ""
    if k == "dataset_label" and p["name"] in spec.datasets:
        ds = spec.datasets[p["name"]]
        if ds.label.strip() != p["label"]:
            yield ds.name, "", f'label is "{ds.label}", expected "{p["label"]}"', ds.row
    if k == "dataset_name_for_label":
        for ds in spec.datasets.values():
            if ds.label.strip() == p["label"] and ds.name != p["name"]:
                yield ds.name, "", f'labelled "{p["label"]}" but not named {p["name"]}', ds.row
    if k == "dataset_prefix":
        for ds in spec.datasets.values():
            classed = bool(ds.raw_class.strip())
            if p["classed"] and classed and not ds.name.startswith(p["prefix"]):
                yield ds.name, "", f"has an ADaM class ({ds.raw_class}) but its name does not start with {p['prefix']}", ds.row
            if not p["classed"] and not classed and ds.name.startswith(p["prefix"]):
                yield ds.name, "", f"name starts with {p['prefix']} but no ADaM class is given", ds.row


KINDS = {
    "present": k_present, "prohibited": k_prohibited, "pairs_none_present": k_pairs_none_present,
    "same_root": k_same_root, "label_contains": k_label_contains, "format_kind": k_format_kind,
    "numeric": k_numeric, "same_as_adsl": k_same_as_adsl, "same_as_sdtm": k_same_as_sdtm,
    "name_length": k_names, "name_start": k_names, "name_chars": k_names, "label_length": k_names,
    "char_length": k_names,
}
KINDS_WITH_COVERAGE = {
    "allowed_values": k_allowed_values, "forbidden_value": k_forbidden_value,
    "value_length": k_value_check, "value_pattern": k_value_check, "srcdom": k_srcdom,
    "same_as_ig": k_same_as_ig,
}
TOPICS = {"present": "presence", "allowed_values": "values", "forbidden_value": "values", "numeric": "type"}
DATASET_KINDS = {"dataset_exists", "dataset_label", "dataset_name_for_label", "dataset_prefix"}


def run_catalogue(spec: Spec, rules: list[Rule], ig: str, source: str, result: Result) -> None:
    for rule in (r for r in rules if r.ig == ig and not (r.status == "data" and result.data_mode)):
        cov = Coverage(rule, "ran")
        result.coverage.append(cov)
        if rule.status == "data":
            cov.outcome, cov.reason = "data", "needs dataset values"
            continue
        if rule.status == "unsupported" or (rule.kind not in KINDS and rule.kind not in KINDS_WITH_COVERAGE
                                            and rule.kind not in DATASET_KINDS):
            cov.outcome, cov.reason = "unsupported", "phrasing not yet compiled"
            continue
        hits = []
        try:
            if rule.kind in DATASET_KINDS:
                hits = list(k_dataset(rule, spec))
                cov.datasets = len(spec.datasets)
            else:
                for ds in spec.datasets.values():
                    if not applies(rule, ds) or not ds.variables:
                        continue  # an empty dataset is reported once by SPC-I01, not by every rule
                    cov.datasets += 1
                    fn = KINDS.get(rule.kind)
                    hits += list(fn(rule, spec, ds) if fn else KINDS_WITH_COVERAGE[rule.kind](rule, spec, ds, cov))
        except Skip as s:
            cov.outcome, cov.reason = "skipped", str(s)
            continue
        if cov.datasets == 0 and rule.kind not in DATASET_KINDS:
            cov.outcome, cov.reason = "skipped", "no dataset of this class" + (
                f"/subclass ({', '.join(rule.subclasses)})" if rule.subclasses else "")
        seen = set()
        for hit in hits:
            dsn, var, msg, loc = hit[:4]
            severity = hit[4] if len(hit) > 4 else "Error"  # Warning: the spec cannot show the rule is met
            if (dsn, var, msg) in seen:
                continue
            seen.add((dsn, var, msg))
            cov.findings += 1
            topic = rule.params.get("attr") if rule.kind == "same_as_ig" else TOPICS.get(rule.kind, "")
            result.findings.append(Finding(
                rule=rule.ref, source=source, severity=severity, dataset=dsn, variable=var, message=msg,
                rule_text=rule.text + (f" (when: {rule.condition})" if rule.condition else ""),
                cited=rule.cited, location=loc, topic=topic))
