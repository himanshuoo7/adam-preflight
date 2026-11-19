"""Controlled Terminology checks (CT-xx): spec codelists against CDISC CT.

A spec codelist is matched to a CDISC codelist, in order of confidence:
  1. the NCI codelist code the spec gives (define.xml Alias, "NCI Codelist Code");
  2. the CDISC codelist the standard binds to the variable (SEX -> C66731, from the
     ADaM IG, or the SDTMIG for SDTM variables copied into ADaM);
  3. a codelist ID or name equal to a CDISC codelist's submission value (NY, AGEU).
Sponsor codelists that match nothing are left alone.
"""
from __future__ import annotations

import json
from collections import defaultdict
from functools import lru_cache
from importlib import resources

from .ct import CT, CdiscCodelist
from .engine import Finding, Result
from .model import Codelist, Spec
from .patterns import has_placeholder, matches

_IG_MAPS = {"1.0": ["adam-adamig-1-0", "adam-adam-adae-1-0", "adam-adam-tte-1-0"],
            "1.1": ["adam-adamig-1-1", "adam-adam-occds-1-0", "adam-adam-tte-1-0"],
            "1.2": ["adam-adamig-1-2", "adam-adam-occds-1-0", "adam-adam-tte-1-0"],
            "1.3": ["adam-adamig-1-3", "adam-adam-occds-1-1", "adam-adam-tte-1-0"]}
_SDTM_MAP = "sdtmig-3-4"


@lru_cache(maxsize=1)
def _maps() -> dict:
    return json.loads(resources.files("adam_preflight").joinpath("data/codelist_maps.json").read_text())


def bound_codelists(ig: str, name: str, include_sdtm: bool = True) -> list[str]:
    """CDISC codelist codes the standards bind to a variable name. With include_sdtm,
    SDTM variables copied into ADaM (AESEV) also get their SDTMIG binding."""
    for key in _IG_MAPS.get(ig, []) + ([_SDTM_MAP] if include_sdtm else []):
        m = _maps().get(key, {})
        if name in m:
            return m[name]
        for pat, codes in m.items():
            if has_placeholder(pat) and matches(pat, [name]):
                return codes
    return []


def _f(rule, sev, ds, var, msg, loc, ct: CT):
    return Finding(rule=rule, source=ct.label, severity=sev, dataset=ds, variable=var, message=msg,
                   cited=ct.label, location=loc, topic="ct")


def _match(spec_cl: Codelist, bound: list[str], ct: CT) -> tuple[CdiscCodelist | None, str]:
    if spec_cl.nci_code:
        return ct.codelists.get(spec_cl.nci_code), "NCI code in the spec"
    best, best_overlap = None, -1
    for code in bound:
        c = ct.codelists.get(code)
        if c:
            overlap = len(set(spec_cl.terms) & set(c.terms))
            if overlap > best_overlap:
                best, best_overlap = c, overlap
    if best:
        return best, "standard binding of the variable"
    for key in (spec_cl.id, spec_cl.name):
        c = ct.by_submission.get((key or "").upper())
        if c:
            return c, "codelist name"
    return None, ""


def run_ct_checks(spec: Spec, result: Result, ct: CT) -> None:
    users = defaultdict(list)  # spec codelist id -> variables using it
    bound_by_cl = defaultdict(set)
    for ds in spec.datasets.values():
        for n, v in ds.variables.items():
            codes = bound_codelists(result.ig, n)
            if v.codelist:
                users[v.codelist].append(f"{ds.name}.{n}")
                bound_by_cl[v.codelist].update(codes)
            elif codes and v.is_character and n not in {vl.variable for vl in spec.value_level if vl.dataset == ds.name}:
                c = ct.codelists.get(codes[0])
                if c:
                    result.findings.append(_f("CT08", "Warning", ds.name, n,
                                              f"no codelist; the standard binds {n} to CDISC codelist {c.submission} ({c.code})",
                                              v.row, ct))
    for vl in spec.value_level:
        if vl.codelist:
            users[vl.codelist].append(f"{vl.dataset}.{vl.variable} [{vl.where_text}]")

    for cid, used in users.items():
        cl = spec.codelists.get(cid)
        if cl is None or not cl.enumerated:
            continue
        where = f"used by {', '.join(used[:6])}" + (" ..." if len(used) > 6 else "")
        cdisc, how = _match(cl, sorted(bound_by_cl[cid]), ct)
        if cl.nci_code and cdisc is None:
            result.findings.append(_f("CT06", "Error", "", cid,
                                      f"NCI codelist code {cl.nci_code} is not in {ct.label} ({where}); if the study uses an "
                                      "earlier CT version, choose that version", cl.row, ct))
            continue
        if cdisc is None:
            continue
        for term in cl.terms:
            t = cdisc.terms.get(term)
            if t:
                code = cl.term_codes.get(term)
                if code and code != t.code:
                    result.findings.append(_f("CT07", "Warning", "", cid,
                                              f'term "{term}" has NCI code {code}; CDISC gives {t.code} in {cdisc.submission}', cl.row, ct))
                continue
            alias = cdisc.find_alias(term)
            if alias:
                same_but_case = alias.value.lower() == term.strip().lower()
                result.findings.append(_f("CT03" if same_but_case else "CT04", "Error", "", cid,
                                          f'term "{term}" should be the CDISC submission value "{alias.value}" '
                                          f"({cdisc.submission}, matched by {how}; {where})", cl.row, ct))
            elif cdisc.extensible:
                result.findings.append(_f("CT02", "Warning", "", cid,
                                          f'"{term}" extends extensible CDISC codelist {cdisc.submission} ({cdisc.code}); '
                                          f"check no CDISC term fits and explain the extension in the reviewer's guide ({where})",
                                          cl.row, ct))
            else:
                result.findings.append(_f("CT01", "Error", "", cid,
                                          f'"{term}" is not in non-extensible CDISC codelist {cdisc.submission} ({cdisc.code}); '
                                          f"matched by {how}; {where}", cl.row, ct))
        if cl.nci_code and bound_by_cl[cid] and cl.nci_code not in bound_by_cl[cid]:
            want = ", ".join(sorted(bound_by_cl[cid]))
            result.findings.append(_f("CT09", "Warning", "", cid,
                                      f"NCI code {cl.nci_code} differs from the codelist the standard binds ({want}) for {where}",
                                      cl.row, ct))

    declared = {k: v for k, v in spec.ct_versions.items() if v}
    for pub, ver in declared.items():
        if ver[:10] != ct.date and not _close(ver[:10], ct.date):
            result.findings.append(Finding(
                rule="SPC-I14", source="Built-in", severity="Warning", dataset="", variable="",
                message=f"the spec declares {pub} CT {ver} but was checked against {ct.label}"))


def _close(a: str, b: str) -> bool:
    from .ct import nearest
    return nearest(a, [b], days=3) == b
