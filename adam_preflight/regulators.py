"""What the regulators' own validation says about each finding.

PMDA publishes its Study Data Validation Rules (Excel, public, on pmda.go.jp) with a
severity per rule: Reject (the submission is not accepted), Error or Warning. Its
ADaM rule ids follow CDISC's conformance rule numbers (AD0064 is CDISC rule 64; a
renumbered rule keeps its legacy number, so CDISC 719 is AD0090), and its Define-XML
rules (DDxxxx, ODxxxx) cover what the Define-XML conformance rules cover. Each
finding is annotated with the PMDA rule and severity that applies to the chosen
ADaMIG / Define-XML version.

FDA has no ADaM rules in its validator rules; its ADaM expectations are in the Study
Data Technical Conformance Guide (TCG), including the eCTD technical rejection
criteria. The checkable ones are implemented here as FDA-xx findings.
"""
from __future__ import annotations

import re

import openpyxl

from .engine import Finding, Result
from .model import Spec

# Built-in and Define-XML findings -> PMDA rule ids with the same meaning.
_DEF_TO_PMDA = {
    "DEF-SCHEMA": "DD0001", "DEF-2": "OD0012", "DEF-65": "OD0046", "DEF-74": "DD0016", "DEF-151": "OD0048",
    "DEF-163": "DD0017", "DEF-30": "DD0071", "DEF-83": "DD0071", "DEF-127": "DD0071", "DEF-148": "DD0071",
    "DEF-177": "DD0071", "DEF-256": "DD0071", "DEF-112": "DD0052", "DEF-108": "DD0047", "DEF-109": "DD0048",
    "DEF-110": "DD0049", "DEF-106": "DD0046", "DEF-252": "DD0053", "DEF-131": "DD0054", "DEF-119": "DD0056",
    "DEF-125": "DD0056", "DEF-121": "DD0120", "DEF-122": "DD0121", "DEF-124": "DD0122", "DEF-152": "DD0125",
    "DEF-153": "DD0128", "DEF-167": "DD0130", "DEF-172": "DD0131", "DEF-175": "OD0078", "DEF-183": "DD0076",
    "DEF-194": "DD0076", "DEF-185": "DD0077", "DEF-196": "DD0077", "DEF-238": "DD0077", "DEF-186": "DD0029",
    "DEF-201": "DD0029", "DEF-187": "DD0132", "DEF-202": "DD0132", "DEF-209": "DD0104", "DEF-141": "OD0070",
    "DEF-145": "OD0071", "DEF-143": "DD0068", "DEF-142": "DD0123", "DEF-154": "DD0072", "DEF-155": "DD0072",
    "DEF-73": "DD0042", "DEF-97": "DD0031", "DEF-98": "DD0032", "DEF-99": "DD0032", "DEF-149": "DD0124",
    "DEF-240": "DD0133", "DEF-242": "DD0134", "DEF-260": "DD0135", "DEF-265": "DD0136", "DEF-266": "DD0137",
    "DEF-35": "DD0119", "DEF-263": "DD0022", "DEF-249": "DD0129", "DEF-44": "DD0075", "DEF-159": "DD0075",
    "DEF-48": "DD0037", "DEF-50": "DD0037", "DEF-70": "DD0040",
    "CT01": "DD0024", "CT02": "DD0024", "CT03": "DD0024", "CT04": "DD0024", "CT06": "DD0033", "CT07": "DD0028",
    "SPC-G01": "AD0018", "SPC-G03": "AD0047",
}


class Pmda:
    def __init__(self, path: str):
        wb = openpyxl.load_workbook(path, read_only=True)
        self.version = ""
        self.rules: dict[str, dict] = {}
        for sheet, cols in (("ADaM Rules", ("1.0", "1.1", "1.2", "1.3")), ("Define-XML Rules", ("2.0", "2.1"))):
            rows = [r for r in wb[sheet].iter_rows(values_only=True) if any(c is not None for c in r)]
            m = re.search(r"v(\d+\.\d+)", str(rows[0][0]))
            self.version = self.version or (m.group(1) if m else "")
            hdr = [str(h).strip() if h is not None else "" for h in rows[1]]
            for r in rows[2:]:
                d = dict(zip(hdr, r))
                rid = str(d.get("RULE ID") or "").strip()
                if rid:
                    self.rules[rid] = {"severity": str(d.get("PMDA Severity") or "").strip(),
                                       "message": str(d.get("MESSAGE") or ""),
                                       "versions": {c for c in cols if str(d.get(c) or "").strip().upper() == "X"}}
        self.label = f"PMDA Validation Rules v{self.version}"

    def applicable(self, base: str, version: str) -> tuple[str, dict] | None:
        """AD0005 or its version variants (AD0005A, AD0005B) that apply to a version."""
        for rid, r in self.rules.items():
            if re.fullmatch(re.escape(base) + r"[A-Z]?", rid) and (not version or version in r["versions"]):
                return rid, r
        return None


def annotate(result: Result, pmda: Pmda, legacy: dict[str, str]) -> None:
    define_v = result.define_version or "2.1"
    for f in result.findings:
        if f.message.startswith("no codelist, so"):
            continue  # "could not be checked" is not the violation PMDA rates
        base, version = None, result.ig
        if f.rule.startswith("ADCR-"):
            n = f.rule.split("-")[1]
            for cand in (n, legacy.get(n, "")):
                if cand and cand.isdigit() and pmda.applicable(f"AD{int(cand):04d}", version):
                    base = f"AD{int(cand):04d}"
                    break
        else:
            base = _DEF_TO_PMDA.get(f.rule)
            if base and base.startswith(("DD", "OD")):
                version = define_v
        hit = pmda.applicable(base, version) if base else None
        if hit:
            f.regulators = f"PMDA {hit[0]} ({hit[1]['severity']})"


# ---------------------------------------------------------------- FDA

TCG = "FDA Study Data Technical Conformance Guide (Oct 2026) §4.1.2"
_SDTM_LABELS = {"ADVERSE EVENTS", "DEMOGRAPHICS", "LABORATORY TEST RESULTS", "VITAL SIGNS", "CONCOMITANT MEDICATIONS",
                "CONCOMITANT/PRIOR MEDICATIONS", "MEDICAL HISTORY", "EXPOSURE", "DISPOSITION", "QUESTIONNAIRES",
                "ECG TEST RESULTS", "SUBJECT VISITS", "PROTOCOL DEVIATIONS", "PHYSICAL EXAMINATION", "SUBSTANCE USE"}
_CORE = ("STUDYID", "USUBJID", "SITEID", "AGE", "SEX", "RACE")


def _fda(rule, sev, ds, var, msg, loc=""):
    return Finding(rule=rule, source="FDA", severity=sev, dataset=ds, variable=var, message=msg, cited=TCG,
                   location=loc, regulators="FDA")


def run_fda_checks(spec: Spec, result: Result) -> None:
    out = result.findings
    if "ADSL" not in spec.datasets and spec.datasets:
        out.append(_fda("FDA-TRC1736", "Error", "ADSL", "", "no ADSL: FDA's technical rejection criteria (eCTD validation 1736) "
                        "require the ADSL dataset for ADaM data; the submission would be rejected", ""))
    sdtm_labels = set(_SDTM_LABELS)
    if spec.sdtm_labels:
        sdtm_labels |= {v.upper() for v in spec.sdtm_labels.values()}
    adsl = spec.datasets.get("ADSL")
    for ds in spec.datasets.values():
        if ds.label and ds.label.strip().upper() in sdtm_labels:
            out.append(_fda("FDA-TCG01", "Warning", ds.name, "", f'dataset label "{ds.label}" is the same as an SDTM dataset label; '
                            "FDA asks ADaM labels to differ (e.g. not just \"Adverse Events\" for ADAE)", ds.row))
        if ds.name == "ADSL" or not ds.variables:
            continue
        missing = [v for v in _CORE if v not in ds.variables and (adsl is None or v in adsl.variables)]
        if missing:
            out.append(_fda("FDA-TCG02", "Notice", ds.name, "", f"core variables not carried into this dataset: {', '.join(missing)}; "
                            "FDA expects the core variables an analysis needs in each ADaM dataset", ds.row))
        if ds.adam_class == "BDS" and ds.subclass != "TTE":
            if not ({"ADY", "ASTDY"} & set(ds.variables)):
                out.append(_fda("FDA-TCG03", "Warning", ds.name, "ADY", "repeated-measures dataset without a relative day (ADY); "
                                "FDA asks for one with the visit timing variables", ds.row))
            if not ({"AVISIT", "AVISITN", "ATPT", "ATPTN"} & set(ds.variables)):
                out.append(_fda("FDA-TCG03", "Warning", ds.name, "AVISIT", "repeated-measures dataset without visit timing "
                                "(AVISIT/AVISITN)", ds.row))
        # analysis dates derived from SDTM --DTC (ADSL copies such as TRTSDT and TTE dates are not)
        numeric_dates = [n for n in ("ADT", "ASTDT", "AENDT") if n in ds.variables and ds.variables[n].is_numeric]
        iso = [n for n in ds.variables if n.endswith("DTC")]
        if numeric_dates and not iso and ds.adam_class in ("BDS", "OCCDS") and ds.subclass != "TTE":
            out.append(_fda("FDA-TCG04", "Notice", ds.name, "", f"numeric dates ({', '.join(numeric_dates[:4])}) without the SDTM "
                            "ISO 8601 character dates; FDA asks to keep them for traceability", ds.row))
    if "ADLB" in spec.datasets and "ADLC" not in spec.datasets:
        out.append(_fda("FDA-TCG05", "Notice", "ADLB", "", "FDA expects lab results twice: ADLB in SI units and ADLC, structured "
                        "identically, in conventional units; no ADLC is in the spec", spec.datasets["ADLB"].row))
