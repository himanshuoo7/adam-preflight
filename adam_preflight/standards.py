"""ADaM standard metadata (CDISC Library content, bundled from CDISC CORE's cache).

Answers: for a dataset of a given class under a given ADaMIG version, which
variables does the standard define, with which label, type, core status, value list
and CDISC codelist?
"""
from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources

from .model import Dataset
from .patterns import has_placeholder, matches

# Which standard documents define each class, per ADaMIG version. OCCDS v1.1 was
# published with ADaMIG 1.3; TTE variables come from the ADaM TTE document.
_DOCS = {
    "1.0": {"ADSL": [("adamig-1-0", "ADSL")], "BDS": [("adamig-1-0", "BDS")],
            "OCCDS": [("adam-adae-1-0", "ADAE")], "TTE": [("adam-tte-1-0", "BDS for TTE")]},
    "1.1": {"ADSL": [("adamig-1-1", "ADSL")], "BDS": [("adamig-1-1", "BDS")],
            "OCCDS": [("adam-occds-1-0", "OCCDS")], "TTE": [("adam-tte-1-0", "BDS for TTE")]},
    "1.2": {"ADSL": [("adamig-1-2", "ADSL")], "BDS": [("adamig-1-2", "BDS")],
            "OCCDS": [("adam-occds-1-0", "OCCDS")], "TTE": [("adam-tte-1-0", "BDS for TTE")]},
    "1.3": {"ADSL": [("adamig-1-3", "ADSL")], "BDS": [("adamig-1-3", "BDS")],
            "OCCDS": [("adam-occds-1-1", "OCCDS")], "AE": [("adam-occds-1-1", "AE")],
            "TTE": [("adam-tte-1-0", "BDS for TTE")]},
}
_DOC_TITLES = {
    "adamig": "ADaMIG", "adam-occds": "OCCDS", "adam-adae": "ADAE", "adam-tte": "ADaM TTE",
    "adam-md": "ADaMIG-MD", "adam-nca": "ADNCA", "adam-poppk": "ADaM popPK",
}


@lru_cache(maxsize=1)
def _data() -> dict:
    text = resources.files("adam_preflight").joinpath("data/adam_standards.json").read_text()
    return json.loads(text)["standards"]


def doc_title(doc: str) -> str:
    stem, _, ver = doc.rpartition("-")
    stem, _, major = stem.rpartition("-")
    return f"{_DOC_TITLES.get(stem, stem)} v{major}.{ver}"


def structures_for(ig: str, ds: Dataset) -> list[tuple[str, str]]:
    """(document, structure) pairs whose variables a dataset may use."""
    docs = _DOCS.get(ig, {})
    cls = ds.adam_class
    if cls == "ADSL":
        return docs.get("ADSL", [])
    if cls == "BDS":
        out = list(docs.get("BDS", []))
        if ds.subclass == "TTE":
            out += docs.get("TTE", [])
        if ds.subclass == "NCA":
            out += [("adam-nca-1-0", "ADNCA")]
        if ds.subclass == "POPPK":
            out += [("adam-poppk-1-0", "ADPPK")]
        if "MEDICAL DEVICE" in ds.raw_class.upper():
            out += [("adam-md-1-0", "MDBDS")]
        return out
    if cls == "OCCDS":
        if ds.subclass == "AE" and "AE" in docs:
            return docs["AE"]
        out = list(docs.get("OCCDS", []))
        if "MEDICAL DEVICE" in ds.raw_class.upper():
            out += [("adam-md-1-0", "MDOCCDS")]
        return out
    if cls == "DEVICE":
        return [("adam-md-1-0", "ADDL")]
    return []


def standard_variables(ig: str, ds: Dataset) -> dict[str, dict]:
    """IG variable name (with placeholders) -> metadata plus the citing document."""
    out: dict[str, dict] = {}
    for doc, struct in structures_for(ig, ds):
        s = _data().get(doc, {}).get("structures", {}).get(struct)
        if not s:
            continue
        for name, meta in s["variables"].items():
            out.setdefault(name, dict(meta, doc=doc_title(doc), structure=struct))
    return out


def lookup(std: dict[str, dict], name: str) -> tuple[str, dict, dict] | None:
    """The IG entry a variable name instantiates: exact name first, then patterns
    (ANL01FL -> ANLzzFL). Returns (IG name, metadata, captured placeholders)."""
    if name in std:
        return name, std[name], {}
    for ig_name, meta in std.items():
        if has_placeholder(ig_name):
            m = matches(ig_name, [name])
            if m:
                return ig_name, meta, m[0][1]
    return None
