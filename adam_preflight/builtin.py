"""Checks that are not CDISC catalogue rules.

SPC-Ixx  integrity: the spec contradicts itself or is incomplete (codelists, methods,
         keys, origins, value-level metadata). These break define.xml generation and
         double programming long before any dataset exists.
SPC-Rxx  review: the manual checks ADaM experts recommend (Minjoe & Widel, "Human
         Beings Still Needed", PharmaSUG 2026 DS-134), automated as far as a spec
         allows. They flag candidates for a person to judge, so most are Notices.
"""
from __future__ import annotations

import re
from collections import defaultdict

from .engine import Finding, Result
from .model import Spec

SOURCE = "Built-in"
PAPER = "Minjoe & Widel, PharmaSUG 2026 DS-134"

# Character variables that legitimately have no codelist.
_FREE_TEXT = re.compile(
    r"^(STUDYID|USUBJID|SUBJID|SITEID|INVID|INVNAM|SPDEVID|PARAM|PARAMCD|.*DTC|.*TERM|.*DECOD|.*LLT|"
    r".*HLT|.*HLGT|.*SOC|.*BODSYS|.*PTCD|.*LLTCD|.*COMMENT|.*TXT|.*NAM|.*SPID|.*REFID|.*GRPID|"
    r"AVALC|SRCDOM|SRCVAR|.*ELTM|.*DUR|.*TPTREF|VISIT|AVISIT|ATPT|.*CAT\d*|PARCAT\d*|.*REAS|.*REASP?)$")
_BDS_ONLY = ("PARAM", "PARAMCD", "AVAL", "AVALC", "ABLFL", "BASE", "BASEC", "CHG", "PCHG", "DTYPE", "AVISIT")
_DATE_FMT = re.compile(r"^(DATE|E8601DA|IS8601DA|YYMMDD|MMDDYY|DDMMYY|DATETIME|E8601DT|IS8601DT|TIME|TOD|E8601TM)\d*\.?\d*$", re.I)


def _f(rule, sev, ds, var, msg, loc="", cited=""):
    return Finding(rule=rule, source=SOURCE, severity=sev, dataset=ds, variable=var, message=msg,
                   cited=cited, location=loc)


def integrity(spec: Spec):
    for w in spec.warnings:
        m = re.match(r"^(\w+)(?:\.(\w+))?", w)
        yield _f("SPC-I00", "Warning", m.group(1) if m else "", (m.group(2) or "") if m else "", w)

    paramcd_vals = {}
    missing_domains: dict[tuple[str, str], list[str]] = defaultdict(list)  # (dataset, domain) -> variables
    for ds in spec.datasets.values():
        if not ds.variables:
            yield _f("SPC-I01", "Error", ds.name, "", "dataset is listed but has no variables", ds.row)
        listed = not ds.row.startswith("(")  # datasets only seen on the variables sheet are reported by SPC-I00
        if not ds.adam_class and not ds.raw_class and listed:
            yield _f("SPC-I02", "Warning", ds.name, "", "no ADaM class given, so class-specific CDISC rules did not run", ds.row)
        elif ds.raw_class and not ds.adam_class:
            yield _f("SPC-I02", "Warning", ds.name, "", f'class "{ds.raw_class}" is not an ADaM class this tool recognises; class-specific rules did not run', ds.row)
        if ds.adam_class == "OTHER":
            names = set(ds.variables)
            looks = ("OCCDS" if names & {"TRTEMFL", "AEDECOD", "CMDECOD", "AEBODSYS"} or any(n.startswith("AOCC") for n in names)
                     else "BDS" if {"PARAMCD", "AVAL"} <= names or {"PARAMCD", "AVALC"} <= names else "")
            if looks:
                yield _f("SPC-I12", "Notice", ds.name, "", f"classed ADaM OTHER but has {looks} variables, so {looks} rules "
                         f"(for example TRTEMFL must be Y or null) did not run; use the {looks} class if it fits", ds.row)
        if not ds.keys and ds.variables and listed:
            yield _f("SPC-I03", "Warning", ds.name, "", "no key variables given", ds.row)
        for k in ds.keys:
            if ds.variables and k not in ds.variables:
                yield _f("SPC-I03", "Error", ds.name, k, f"key variable {k} is not a variable of {ds.name}", ds.row)
        has_vlm = {vl.variable for vl in spec.value_level if vl.dataset == ds.name}
        for n, v in ds.variables.items():
            if not v.data_type:
                yield _f("SPC-I04", "Error", ds.name, n, "no data type", v.row)
            elif v.is_character and not v.length:
                yield _f("SPC-I04", "Warning", ds.name, n, "character variable has no length", v.row)
            if v.codelist and v.codelist not in spec.codelists:
                yield _f("SPC-I05", "Error", ds.name, n, f"codelist {v.codelist} is not defined in the spec", v.row)
            cl = spec.codelists.get(v.codelist)
            if cl and cl.data_type and v.data_type and \
                    (cl.data_type.lower() in ("integer", "float")) != v.is_numeric:
                yield _f("SPC-I05", "Warning", ds.name, n, f"codelist {cl.id} is {cl.data_type} but {n} is {v.data_type}", v.row)
            origin = v.origin.lower()
            if v.method_id and v.method_id not in spec.methods:
                yield _f("SPC-I06", "Error", ds.name, n, f"method {v.method_id} is not defined", v.row)
            elif spec.methods and v.method and not v.method_id and len(v.method) < 40 \
                    and re.fullmatch(r"[A-Za-z][\w.\-]*", v.method) and v.method not in spec.methods:
                yield _f("SPC-I06", "Warning", ds.name, n, f'method "{v.method}" looks like a method reference that is not defined', v.row)
            if origin == "derived" and not v.method and n not in has_vlm:
                f = _f("SPC-I07", "Error", ds.name, n, "origin is Derived but no derivation method is given", v.row)
                f.topic = "method"
                yield f
            if origin == "predecessor" and not v.predecessor:
                yield _f("SPC-I08", "Error", ds.name, n, "origin is Predecessor but no predecessor is given", v.row)
            if v.predecessor:
                yield from _predecessor(spec, ds.name, n, v, missing_domains)
        if "PARAMCD" in ds.variables:
            av = spec.allowed_values(ds.variables["PARAMCD"])
            paramcd_vals[ds.name] = av[0] if av else None

    for (dsname, dom), names in sorted(missing_domains.items()):
        yield _f("SPC-I08", "Warning", dsname, "", f"{len(names)} variables come from SDTM {dom}, which is not in the SDTM "
                 f"metadata given: {', '.join(names[:8])}" + (" ..." if len(names) > 8 else ""))

    for vl in spec.value_level:
        ds = spec.datasets.get(vl.dataset)
        if ds is None or vl.variable not in ds.variables:
            yield _f("SPC-I09", "Error", vl.dataset, vl.variable, "value-level row for a variable not in the spec", vl.row)
            continue
        for w in vl.where:
            if w.variable not in ds.variables:
                yield _f("SPC-I09", "Error", vl.dataset, vl.variable, f"where clause uses {w.variable}, which is not in {vl.dataset}", vl.row)
            elif w.variable == "PARAMCD" and paramcd_vals.get(vl.dataset) and w.comparator in ("EQ", "IN"):
                missing = [x for x in w.values if x not in paramcd_vals[vl.dataset]]
                if missing:
                    yield _f("SPC-I10", "Warning", vl.dataset, vl.variable,
                             f"where clause PARAMCD = {', '.join(missing)} is not in the PARAMCD codelist", vl.row)
        if vl.codelist and vl.codelist not in spec.codelists:
            yield _f("SPC-I05", "Error", vl.dataset, vl.variable, f"codelist {vl.codelist} ({vl.where_text}) is not defined", vl.row)
        if vl.origin.lower() == "derived" and not vl.method:
            yield _f("SPC-I07", "Error", vl.dataset, vl.variable, f"value-level origin Derived ({vl.where_text}) has no method", vl.row)

    adsl = spec.datasets.get("ADSL")
    if adsl:
        for ds in spec.datasets.values():
            if ds.name == "ADSL":
                continue
            for n, v in ds.variables.items():
                a = adsl.variables.get(n)
                if a and a.data_type and v.data_type and a.is_numeric != v.is_numeric:
                    yield _f("SPC-I11", "Error", ds.name, n, f"type {v.data_type} differs from ADSL.{n} ({a.data_type})", v.row)


def _predecessor(spec: Spec, dsname, n, v, missing_domains):
    m = re.match(r"^\s*([A-Z][A-Z0-9]{1,7})\.([A-Z][A-Z0-9]{0,7})\s*$", v.predecessor.upper())
    if not m:
        return
    src_ds, src_var = m.groups()
    if src_ds in spec.datasets:
        if spec.datasets[src_ds].variables and src_var not in spec.datasets[src_ds].variables:
            yield _f("SPC-I08", "Warning", dsname, n, f"predecessor {src_ds}.{src_var} is not a variable in the spec", v.row)
    elif spec.sdtm is not None and src_ds in spec.sdtm and src_var not in spec.sdtm[src_ds]:
        yield _f("SPC-I08", "Warning", dsname, n, f"predecessor {src_ds}.{src_var} is not in the SDTM metadata", v.row)
    elif spec.sdtm is not None and src_ds not in spec.sdtm and not src_ds.startswith("AD"):
        missing_domains[(dsname, src_ds)].append(n)


def _sdtm_named(spec: Spec, ds, n: str) -> bool:
    """SDTM variables copied into ADaM keep their SDTM names (AESER, AESDTH...), which
    the paper exempts from the FL-suffix check."""
    if spec.sdtm is not None and any(n in d for d in spec.sdtm.values()):
        return True
    domains = {m.group(1) for v in ds.variables.values()
               for m in [re.match(r"^([A-Z]{2})\.", v.predecessor.upper())] if m}
    domains |= {ds.name[2:4]} if ds.name.startswith("AD") and len(ds.name) >= 4 else set()
    return n[:2] in domains


def review(spec: Spec):
    sources = defaultdict(set)  # SDTM domain -> ADaM datasets drawing from it
    for ds in spec.datasets.values():
        no_cl = []
        vlm_vars = {vl.variable for vl in spec.value_level if vl.dataset == ds.name}
        for n, v in ds.variables.items():
            m = re.match(r"^([A-Z]{2})\.", v.predecessor.upper())
            if m and m.group(1) not in spec.datasets:
                sources[m.group(1)].add(ds.name)
            text = v.method or ""
            if len(text) > 80 and n not in vlm_vars:
                if re.search(r"\b(if|when)\b.*\bPARAM(CD)?\b", text, re.I | re.S):
                    yield _f("SPC-R01", "Notice", ds.name, n, "derivation branches on PARAMCD/PARAM; split it into value-level metadata", v.row, PAPER)
                elif len(text) > 400:
                    yield _f("SPC-R02", "Notice", ds.name, n, f"derivation is {len(text)} characters; consider moving detail to the ADRG and summarising here", v.row, PAPER)
            if v.origin.lower() == "assigned" and not v.comment and not v.method:
                yield _f("SPC-R03", "Notice", ds.name, n, "origin is Assigned but nothing says how it is assigned", v.row, PAPER)
            if n == "AVALC" and not v.codelist and n not in vlm_vars:
                yield _f("SPC-R04", "Warning", ds.name, n, "AVALC has no codelist; if it only holds AVAL as text it should not exist (ADaMIG 1.3 §3.3.4)", v.row, PAPER)
            elif v.is_character and not v.codelist and n not in vlm_vars and not _FREE_TEXT.match(n) \
                    and not (v.origin.lower() == "predecessor"):
                no_cl.append(n)
            av = spec.allowed_values(v) if v.codelist else None
            if av and av[0] and av[0] <= {"Y", "N"} and not n.endswith("FL") and n != "AVALC" \
                    and v.origin.lower() != "predecessor" and not _sdtm_named(spec, ds, n):
                yield _f("SPC-R05", "Notice", ds.name, n, "holds only Y/N but the name does not end in FL", v.row, PAPER)
            if v.is_numeric and v.format and _DATE_FMT.match(v.format) and not re.search(r"(DT|TM|DTM)$", n):
                yield _f("SPC-R06", "Warning", ds.name, n, f"has date/time format {v.format} but the name does not end in DT, TM or DTM (ADaMIG §3.1.5)", v.row, PAPER)
            if re.search(r"(DTF|TMF)$", n):
                base = n[:-1]
                tgt = ds.variables.get(base) or ds.variables.get(n[:-3] + "DTM")
                if tgt is not None and not tgt.method:
                    yield _f("SPC-R07", "Warning", ds.name, n, f"imputation flag present but {tgt.name} has no derivation describing the imputation rule", v.row, PAPER)
            if ds.adam_class == "OCCDS" and (n in _BDS_ONLY or re.fullmatch(r"CRIT\d+(FL)?", n)):
                yield _f("SPC-R08", "Warning", ds.name, n, f"{n} is a BDS variable and does not belong in an occurrence dataset", v.row, PAPER)
            if n == "DTYPE" and av:
                bad = sorted(av[0] & {"DERIVED", "SUMMARY"})
                if bad:
                    yield _f("SPC-R09", "Warning", ds.name, n, f"DTYPE codelist has {', '.join(bad)}; DTYPE marks derived rows within a parameter, not whole derived parameters (ADaMIG §3.3.5)", v.row, PAPER)
            if n == "AVISIT" and av and any("UNSCHED" in x.upper() for x in av[0]):
                yield _f("SPC-R10", "Notice", ds.name, n, "AVISIT includes an unscheduled value; confirm the SAP analyses it", v.row, PAPER)
        if no_cl:
            yield _f("SPC-R11", "Notice", ds.name, "", f"{len(no_cl)} character variables have no codelist: {', '.join(no_cl[:12])}" + (" ..." if len(no_cl) > 12 else ""), ds.row, PAPER)
    for dom, dsets in sorted(sources.items()):
        if len(dsets) > 1:
            for name in sorted(dsets):
                ds = spec.datasets[name]
                if not ds.comment:
                    yield _f("SPC-R12", "Notice", name, "", f"one of {len(dsets)} datasets built from SDTM {dom} ({', '.join(sorted(dsets))}); "
                             "its metadata should say which subset it holds", ds.row, PAPER)


def run_builtin(spec: Spec, result: Result) -> None:
    result.findings.extend(integrity(spec))
    result.findings.extend(review(spec))
