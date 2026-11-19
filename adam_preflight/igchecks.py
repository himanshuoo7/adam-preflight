"""Checks against the ADaM standard documents' own variable metadata (SPC-Gxx).

These cover what the conformance-rule catalogue leaves to the IG text: required
variables of each structure, standard labels and types, and the IG's value lists
(ABLFL, ANLzzFL and ONTRTFL are "Y or null"; population flags "Y or N").
"""
from __future__ import annotations

from .engine import Finding, Result
from .model import Dataset, Spec
import re

from .patterns import has_placeholder, matches
from .standards import lookup, standard_variables

SOURCE = "ADaM standard metadata"


def _f(rule, sev, ds, var, msg, loc, cited, topic):
    return Finding(rule=rule, source=SOURCE, severity=sev, dataset=ds, variable=var, message=msg,
                   cited=cited, location=loc, topic=topic)


def _type(t: str) -> str:
    return {"char": "Char", "num": "Num"}.get(t.lower(), t)


def run_ig_checks(spec: Spec, result: Result) -> None:
    ig = result.ig
    # ADSL variables may be copied into any other dataset (ADaMIG 1.3 §3.1.2), so a BDS
    # dataset's SEX or a sponsor ADSL flag is not "non-standard" there.
    ig_adsl = standard_variables(ig, Dataset(name="ADSL", adam_class="ADSL"))
    spec_adsl = set(spec.datasets["ADSL"].variables) if "ADSL" in spec.datasets else set()
    for ds in spec.datasets.values():
        if not ds.variables:
            continue
        std = standard_variables(ig, ds)
        if not std:
            continue
        nonstandard = []
        for n, v in ds.variables.items():
            hit = lookup(std, n)
            if hit is None:
                copied = ds.name != "ADSL" and (n in spec_adsl or lookup(ig_adsl, n) is not None)
                if not copied and not _sdtm_variable(spec, v):
                    nonstandard.append(n)
                continue
            ig_name, meta, _caps = hit
            cited = f"{meta['doc']} {meta['structure']}.{ig_name}"
            ig_type = _type(meta.get("type", ""))
            mine = "Num" if v.is_numeric else "Char" if v.data_type else ""
            if ig_type in ("Char", "Num") and mine and mine != ig_type:
                result.findings.append(_f("SPC-G02", "Error", ds.name, n,
                                          f"{n} is {v.data_type} but the IG defines it as {ig_type}", v.row, cited, "type"))
            if not has_placeholder(ig_name) and meta.get("label") and v.label and \
                    " ".join(v.label.split()) != meta["label"]:
                # Indexed variables (ANLzzFL...) carry study-specific labels by design.
                result.findings.append(_f("SPC-G01", "Warning", ds.name, n,
                                          f'label "{v.label}" differs from the IG label "{meta["label"]}"', v.row, cited, "label"))
            vals = meta.get("values") or []
            if vals:
                av = spec.allowed_values(v)
                if av:
                    extra = sorted(av[0] - set(vals))
                    if extra:
                        result.findings.append(_f(
                            "SPC-G04", "Error", ds.name, n,
                            f"codelist {v.codelist or '(value level)'} allows {', '.join(extra)}; the IG lists only "
                            f"{', '.join(vals)}" + ("" if meta.get('core') == "Req" else " (or null)"), v.row, cited, "values"))
        present = set(ds.variables)
        domain = ds.name[2:4] if ds.name.startswith("AD") else ""
        for ig_name, meta in std.items():
            if meta.get("core") != "Req":
                continue
            if ig_name.startswith("--"):  # --TERM / --SEQ: required with the dataset's own domain prefix
                if not any(True for _ in matches(ig_name, present)):
                    result.findings.append(_f("SPC-G03", "Error", ds.name, ig_name,
                                              f"{ig_name} (with the domain prefix, e.g. {(domain or 'AE') + ig_name[2:]}) is required in "
                                              f"{meta['structure']} but missing", ds.row, f"{meta['doc']} {meta['structure']}.{ig_name}", "presence"))
                continue
            if has_placeholder(ig_name):
                continue  # indexed Req variables (TRTxxP) are handled by the catalogue's rules
            if ds.adam_class == "OCCDS" and re.match(r"^(AE|CM|MH|CE|DV|PR|EX|DS|HO|SU)[A-Z]", ig_name) and ig_name[:2] != domain:
                continue  # CMTRT is required in a medication dataset, not in ADAE
            if ig_name in ("AVAL", "AVALC") and {"AVAL", "AVALC"} & present:
                continue  # ADaMIG 1.0 marks both Req, but one of them is what the IG requires (CDISC rule 198)
            if ig_name not in present:
                result.findings.append(_f("SPC-G03", "Error", ds.name, ig_name,
                                          f"{ig_name} is required in {meta['structure']} but missing",
                                          ds.row, f"{meta['doc']} {meta['structure']}.{ig_name}", "presence"))
        result.nonstandard[ds.name] = nonstandard


_SDTM_TIMING = {"VISIT", "VISITNUM", "VISITDY", "EPOCH", "TAETORD", "RFSTDTC", "RFENDTC", "RFXSTDTC",
                "RFXENDTC", "RFICDTC", "RFPENDTC", "DTHDTC", "DMDTC", "DMDY"}


def _sdtm_variable(spec: Spec, v) -> bool:
    """An SDTM variable kept unchanged: known from SDTM metadata, from its own
    predecessor (QS.QSSEQ for QSSEQ), or an SDTM timing/reference variable."""
    if spec.sdtm is not None and any(v.name in d for d in spec.sdtm.values()):
        return True
    pred = v.predecessor.strip().upper()
    if pred.split(".")[-1] == v.name and "." in pred and not pred.startswith("AD"):
        return True
    return v.name in _SDTM_TIMING
