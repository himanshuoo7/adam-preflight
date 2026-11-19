"""PMDA severities on findings, and FDA conformance-guide checks."""
import openpyxl

from adam_preflight.api import validate
from adam_preflight.catalogue import compile_row
from adam_preflight.readers.excel import read_excel
from adam_preflight.regulators import Pmda

from conftest import p21_workbook, var, yn
from test_catalogue import row

ADSL, BDS, OCC = "SUBJECT LEVEL ANALYSIS DATASET", "BASIC DATA STRUCTURE", "OCCURRENCE DATA STRUCTURE"


def pmda_workbook(path):
    """The layout of PMDA's ValidationRules workbook, with a few rules."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "ADaM Rules"
    ws.append(["ADaM Rules v6.0"])
    ws.append(["RULE ID", "MESSAGE", "DESCRIPTION", "DOMAINS", "PMDA Severity", "1.0", "1.1", "1.2", "1.3", "PMDA NOTES"])
    ws.append(["AD0001", "Missing ADSL dataset", "", "GLOBAL", "Reject", "X", "X", "X", "X", ""])
    ws.append(["AD0064", "TRTxxAN is present, but TRTxxA is not present", "", "ADSL", "Error", "X", "X", "X", "X", ""])
    ws.append(["AD0090", "No treatment variables", "", "BDS", "Error", "", "X", "X", "X", ""])
    ws.append(["AD0005", "*FL value is not Y, N or null", "", "ALL", "Error", "X", "X", "", "", ""])
    ws.append(["AD0005B", "*FL value is not Y, N or null", "", "ALL", "Warning", "", "", "X", "X", ""])
    d = wb.create_sheet("Define-XML Rules")
    d.append(["Define-XML Rules v6.0"])
    d.append(["RULE ID", "MESSAGE", "DESCRIPTION", "PMDA Severity", "2.0", "2.1", "PMDA NOTES"])
    wb.save(path)
    return str(path)


def spec(tmp_path, with_adsl=True):
    ds = [{"Dataset": "ADLB", "Description": "Laboratory Test Results", "Class": BDS, "Key Variables": "USUBJID"}]
    vs = [var("ADLB", "USUBJID", "Unique Subject Identifier", origin="Assigned", comment="x"),
          var("ADLB", "PARAMCD", "Parameter Code", origin="Assigned", comment="x"),
          var("ADLB", "AVAL", "Analysis Value", typ="float", origin="Derived", method="M"),
          var("ADLB", "ADT", "Analysis Date", typ="integer", format="DATE9.", origin="Derived", method="M"),
          var("ADLB", "XFL", "Some Flag", length=1, codelist="NYU", origin="Derived", method="M")]
    if with_adsl:
        ds.insert(0, {"Dataset": "ADSL", "Description": "Subject-Level Analysis Dataset", "Class": ADSL, "Key Variables": "USUBJID"})
        vs += [var("ADSL", "USUBJID", "Unique Subject Identifier", origin="Assigned", comment="x"),
               var("ADSL", "SEX", "Sex", length=1, origin="Assigned", comment="x"),
               var("ADSL", "TRT01AN", "Actual Treatment for Period 01 (N)", typ="integer", origin="Derived", method="M")]
    return read_excel(p21_workbook(tmp_path / "s.xlsx", ds, vs, codelists=yn() + yn("NYU", ("N", "Y", "U")),
                                   methods=[{"ID": "M", "Description": "x"}]))


RULES = [compile_row(row(64, "TRTxxA is not present", "TRTxxAN is present", ADSL)),
         compile_row(row(5, "A variable has a value that is not Y, N or null", "Variable with a suffix of FL", ig=1.1)),
         compile_row(row(5, "A variable has a value that is not Y, N or null", "Variable with a suffix of FL")),
         compile_row(row(1, "ADSL dataset does not exist", cls=ADSL))]


def test_pmda_severity_follows_rule_and_version(tmp_path):
    pmda = Pmda(pmda_workbook(tmp_path / "pmda.xlsx"))
    assert pmda.label == "PMDA Validation Rules v6.0"
    res = validate(spec(tmp_path), RULES, "1.3", pmda=pmda)
    got = {f.rule: f.regulators for f in res.findings}
    assert got["ADCR-64"] == "PMDA AD0064 (Error)"
    assert got["ADCR-5"] == "PMDA AD0005B (Warning)"  # the variant for ADaMIG 1.2/1.3
    res11 = validate(spec(tmp_path), RULES, "1.1", pmda=pmda)
    assert {f.rule: f.regulators for f in res11.findings}["ADCR-5"] == "PMDA AD0005 (Error)"


def test_legacy_numbers_reach_pmda(tmp_path):
    pmda = Pmda(pmda_workbook(tmp_path / "pmda.xlsx"))
    r = compile_row(dict(row(719, "None of the subject-level or record-level treatment variables defined in the IG is present",
                             cls=BDS), **{"Release Notes": "Legacy rule ID 90 in Conformance Rules v4.0 and earlier."}))
    assert r.legacy == "90"
    from adam_preflight.engine import Finding, Result
    from adam_preflight.regulators import annotate
    res = Result(spec=None, ig="1.3", findings=[Finding("ADCR-719", "x", "Error", "ADLB", "", "m")])
    annotate(res, pmda, {"719": "90"})
    assert res.findings[0].regulators == "PMDA AD0090 (Error)"


def test_fda_checks(tmp_path):
    got = {(f.rule, f.dataset): f for f in validate(spec(tmp_path, with_adsl=False), None, "1.3").findings}
    assert ("FDA-TRC1736", "ADSL") in got  # no ADSL: rejected
    assert "same as an SDTM dataset label" in got[("FDA-TCG01", "ADLB")].message
    assert ("FDA-TCG03", "ADLB") in got  # no ADY / AVISIT in a repeated-measures dataset
    assert ("FDA-TCG04", "ADLB") in got  # ADT without LBDTC
    assert ("FDA-TCG05", "ADLB") in got  # ADLB without ADLC
    with_adsl = {(f.rule, f.dataset) for f in validate(spec(tmp_path), None, "1.3").findings}
    assert ("FDA-TRC1736", "ADSL") not in with_adsl
    assert ("FDA-TCG02", "ADLB") in with_adsl  # SEX is in ADSL but not carried into ADLB
