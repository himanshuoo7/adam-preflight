"""validate(): read a spec, run every applicable check, return a Result."""
from __future__ import annotations

import os

from .builtin import run_builtin
from .ctchecks import run_ct_checks
from .igchecks import run_ig_checks
from .catalogue import CATALOGUE_NAME, Rule, load_catalogue
from .engine import SEVERITY_ORDER, Finding, Result, run_catalogue
from .ig import IG_VERSIONS, norm_ig_version
from .model import Spec
from .readers.define_xml import read_define, read_sdtm_metadata
from .readers.excel import read_excel


def read_spec(path: str, template: str | None = None) -> Spec:
    low = path.lower()
    if low.endswith(".xml"):
        return read_define(path)
    if low.endswith((".xlsx", ".xlsm")):
        return read_excel(path, template)
    raise ValueError(f"{path}: expected a define.xml or an .xlsx spec")


def catalogue_version(path: str) -> str:
    """'ADaM Conformance Rules v5.0.xlsx' -> 'v5.0' (best effort, from the file name)."""
    import re
    m = re.search(r"v(\d+\.\d+)", os.path.basename(path), re.I)
    return f"v{m.group(1)}" if m else ""


def available_versions(rules: list[Rule] | None) -> list[str]:
    """ADaMIG versions the loaded catalogue has rules for (all known ones without a catalogue)."""
    return sorted({r.ig for r in rules if r.ig}) if rules else list(IG_VERSIONS)


def validate(spec: Spec, rules: list[Rule] | None, ig: str, catalogue_label: str = "", ct=None, pmda=None,
             data=None, sdtm_data=None) -> Result:
    """Rules differ by ADaMIG version, so the version is always the user's choice:
    nothing is defaulted. A spec that declares another version is reported."""
    chosen = norm_ig_version(ig)
    if not chosen:
        raise ValueError(f"unknown ADaMIG version {ig!r}; choose one of {', '.join(IG_VERSIONS)}")
    if chosen not in available_versions(rules):
        raise ValueError(f"the rules catalogue has no ADaMIG {chosen} rule set; it has "
                         f"{', '.join(available_versions(rules))}")
    result = Result(spec=spec, ig=chosen, catalogue=catalogue_label, data_mode=bool(data))
    if spec.ig_version and spec.ig_version != chosen:
        result.findings.append(Finding(
            rule="SPC-I13", source="Built-in", severity="Warning", dataset="", variable="",
            message=f"the spec declares ADaMIG {spec.ig_version} but was checked against ADaMIG {chosen}; "
                    "the declared version is what reviewers validate against, so the two must agree"))
    if rules:
        run_catalogue(spec, rules, chosen, catalogue_label or CATALOGUE_NAME, result)
    run_ig_checks(spec, result)
    if ct is not None:
        result.ct = ct.label
        run_ct_checks(spec, result, ct)
    else:
        result.findings.append(Finding(
            rule="SPC-I15", source="Built-in", severity="Warning", dataset="", variable="",
            message="Controlled Terminology was not checked: choose a CDISC CT version (--ct, after "
                    "'adam-preflight ct fetch <date>')"
                    + (f"; the spec declares {', '.join(f'{k} {v}' for k, v in spec.ct_versions.items())}" if spec.ct_versions else "")))
    if spec.source.lower().endswith(".xml"):
        from .definechecks import run_define_checks
        run_define_checks(spec.source, result, ct)
    run_builtin(spec, result)
    if data:
        from .datacheck import run_consistency, run_data_rules, run_value_checks
        result.datasets_checked = sorted(data)
        if not spec.source.endswith("(datasets)"):
            run_consistency(spec, data, result)
        run_value_checks(spec, data, rules, result)
        if rules:
            run_data_rules(spec, data, rules, result, sdtm_data)
    from .regulators import annotate, run_fda_checks
    run_fda_checks(spec, result)
    result.findings = _drop_duplicates(_one_unverifiable_per_variable(result.findings))
    if pmda is not None:
        result.pmda = pmda.label
        annotate(result, pmda, {r.id: r.legacy for r in rules or [] if r.legacy})
    result.findings.sort(key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), f.dataset, f.variable, f.rule))
    return result


def _one_unverifiable_per_variable(findings):
    """A flag with no codelist trips both its own rule (TRTEMFL: Y or null) and the
    generic *FL rule (Y, N or null). Keep the specific one: it states the real limit."""
    first: dict[tuple[str, str], object] = {}
    out = []
    for f in findings:
        if not f.message.startswith("no codelist, so"):
            out.append(f)
            continue
        key = (f.dataset, f.variable)
        if key not in first:
            first[key] = f
            out.append(f)
        elif first[key].rule == "ADCR-5":  # the generic rule loses to any specific one
            out[out.index(first[key])] = f
            first[key] = f
    return out


def catalogue_label(catalogue_path: str | None) -> str:
    return f"{CATALOGUE_NAME} {catalogue_version(catalogue_path)}".strip() if catalogue_path else ""


def _drop_duplicates(findings):
    """When an official rule (catalogue ADCR, Define-XML DEF) and a built-in or IG-metadata
    check report the same thing about the same variable, keep the official one."""
    def is_official(f):
        return f.rule.startswith(("ADCR", "DEF-"))
    official = {(f.dataset, f.variable, f.topic) for f in findings if f.topic and is_official(f)}
    return [f for f in findings
            if not (f.topic and not is_official(f) and (f.dataset, f.variable, f.topic) in official)]


def run(spec_path: str, catalogue_path: str | None, ig: str,
        sdtm_define: str | None = None, template: str | None = None) -> Result:
    spec = read_spec(spec_path, template)
    if sdtm_define:
        spec.sdtm = read_sdtm_metadata(sdtm_define)
    rules = load_catalogue(catalogue_path) if catalogue_path else None
    return validate(spec, rules, ig, catalogue_label(catalogue_path))
