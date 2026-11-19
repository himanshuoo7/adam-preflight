"""ADaM vocabulary: dataset classes, subclasses and IG versions, normalised.

Define-XML 2.0 and 2.1 and sponsor templates all spell these differently
("BASIC DATA STRUCTURE", "BDS", "ADaM BDS"...); everything is reduced to the short
codes below so rules can be matched to datasets.
"""
from __future__ import annotations

import re

IG_VERSIONS = ("1.0", "1.1", "1.2", "1.3")
DEFAULT_IG = "1.3"

_CLASS_ALIASES = {
    "ADSL": ("SUBJECT LEVEL ANALYSIS DATASET", "ADSL", "SUBJECT LEVEL"),
    "BDS": ("BASIC DATA STRUCTURE", "BDS"),
    "OCCDS": ("OCCURRENCE DATA STRUCTURE", "OCCDS", "ADAE", "ADVERSE EVENTS"),
    "OTHER": ("ADAM OTHER", "OTHER"),
    "DEVICE": ("DEVICE LEVEL ANALYSIS DATASET",),
}

# Catalogue class strings -> the classes they cover. Medical-device structures are
# variants of BDS/OCCDS and only apply when a dataset declares itself a device one.
CATALOGUE_CLASSES = {
    "ALL": {"ALL"},
    "SUBJECT LEVEL ANALYSIS DATASET": {"ADSL"},
    "BASIC DATA STRUCTURE": {"BDS"},
    "OCCURRENCE DATA STRUCTURE": {"OCCDS"},
    "DEVICE LEVEL ANALYSIS DATASET": {"DEVICE"},
    "MEDICAL DEVICE BASIC DATA STRUCTURE": {"MD-BDS"},
    "MEDICAL DEVICE OCCURRENCE DATA STRUCTURE": {"MD-OCCDS"},
}

# IG variables whose labels the IG fixes outright. The "{Start Date}"-style label rules
# (a placeholder the producer fills in) do not apply to them: TRTSDT's IG label is
# "Date of First Exposure to Treatment", EOSDT's is "End of Study Date".
FIXED_LABEL_VARS = (
    "TRTSDT", "TRTEDT", "TRTSDTM", "TRTEDTM", "TRTSTM", "TRTETM",
    "TRxxSDT", "TRxxEDT", "TRxxSDTM", "TRxxEDTM", "TRxxSTM", "TRxxETM",
    "EOSDT",
)

_SUBCLASS_ALIASES = {
    "AE": ("ADVERSE EVENT",),
    "TTE": ("TIME-TO-EVENT", "MEDICAL DEVICE TIME-TO-EVENT"),
    "NCA": ("NON-COMPARTMENTAL ANALYSIS",),
    "POPPK": ("POPULATION PHARMACOKINETIC ANALYSIS",),
}


def norm_class(raw: str) -> str:
    """'BASIC DATA STRUCTURE' / 'BDS' / 'ADaM BDS' -> 'BDS'; unknown -> ''."""
    t = re.sub(r"\s+", " ", (raw or "").upper().replace("ADAM ", "")).strip()
    if not t:
        return ""
    if t in ("OTHER", "ADAM OTHER"):
        return "OTHER"
    for code, aliases in _CLASS_ALIASES.items():
        if t in aliases or any(t.startswith(a) for a in aliases):
            return code
    return ""


def norm_subclass(raw: str) -> str:
    t = (raw or "").upper().strip()
    for code, aliases in _SUBCLASS_ALIASES.items():
        if t == code or t in aliases:
            return code
    return ""


def catalogue_subclasses(raw: str) -> set[str]:
    out = set()
    for part in (raw or "").split(";"):
        code = norm_subclass(part)
        if code:
            out.add(code)
    return out


def infer_subclass(name: str, adam_class: str, variables: set[str]) -> str:
    """Define-XML 2.0 has no subclass, so infer the common ones conservatively.
    Only names and variables that the IGs tie to a subclass are used."""
    if adam_class == "OCCDS" and name.upper() == "ADAE":
        return "AE"
    if adam_class == "BDS" and "CNSR" in variables:
        return "TTE"
    if name.upper() == "ADNCA":
        return "NCA"
    if name.upper() == "ADPPK":
        return "POPPK"
    return ""


def norm_ig_version(raw) -> str:
    """1, 1.1000000000000001, 'ADaMIG v1.3', '1.3.0' -> '1.0' / '1.1' / '1.3'."""
    if raw is None:
        return ""
    m = re.search(r"(\d+)(?:\.(\d))?", str(raw))
    if not m:
        return ""
    v = f"{m.group(1)}.{m.group(2) or '0'}"
    return v if v in IG_VERSIONS else ""
