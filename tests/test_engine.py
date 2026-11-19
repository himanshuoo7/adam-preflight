"""End-to-end on a small spec with planted problems, using rules compiled from
catalogue-style rows (no catalogue file needed)."""
from adam_preflight.api import validate
from adam_preflight.catalogue import compile_row
from adam_preflight.readers.excel import read_excel

from conftest import p21_workbook, var, yn
from test_catalogue import row

ADSL = "SUBJECT LEVEL ANALYSIS DATASET"
BDS = "BASIC DATA STRUCTURE"
OCC = "OCCURRENCE DATA STRUCTURE"

RULES = [compile_row(r) for r in [
    row(47, "SITEID is not present", cls=ADSL),
    row(64, "TRTxxA is not present", "TRTxxAN is present", ADSL),
    row(23, "Value is not Y or N", "SAFFL is present", ADSL),
    row(269, "TRTEMFL is not equal to Y or null", cls=OCC),
    row(494, "ABLFL is equal to N", cls=BDS),
    row(509, '*SDT does not contain "Start Date" in the label'),
    row(41, "Variable does not have a date format", "Numeric variable with a suffix of DT"),
    row(144, "PARAMCD starts with a character other than a letter", cls=BDS),
    row(254, "PARAM is present", cls=OCC),
    row(85, "Variables do not have identical labels", "A variable is present with the same name as a variable present in ADSL"),
    row(764, "TRTAGy is not present", "TRTA is present", BDS, var="TRTPGy where y is an integer [1-99, not zero-padded]"),
    row(61, "Neither TRTSDT or TRTSDTM are present", "SDTM.EX is present", ADSL),
    row(154, "Within a given PARAMCD for a subject, more than one record has ABLFL equal to Y", "BASETYPE is not present", BDS),
]]


def spec(tmp_path):
    return read_excel(p21_workbook(
        tmp_path / "spec.xlsx",
        datasets=[
            {"Dataset": "ADSL", "Description": "Subject-Level Analysis Dataset", "Class": ADSL, "Key Variables": "USUBJID"},
            {"Dataset": "ADLB", "Description": "Lab Analysis", "Class": BDS, "Key Variables": "USUBJID, PARAMCD, AVISIT"},
            {"Dataset": "ADAE", "Description": "AE Analysis", "Class": OCC, "Key Variables": "USUBJID, AESEQ"},
        ],
        variables=[
            # ADSL: no SITEID (47), TRT01AN without TRT01A (64), SAFFL allows "U" (23)
            var("ADSL", "USUBJID", "Unique Subject Identifier", origin="Predecessor", predecessor="DM.USUBJID"),
            var("ADSL", "TRT01AN", "Actual Treatment for Period 01 (N)", typ="integer", origin="Derived", method="MT.X"),
            var("ADSL", "SAFFL", "Safety Population Flag", length=1, codelist="NYU", origin="Derived", method="MT.X"),
            # TRTSDT keeps its IG label: no 509; RANDDT has no format (41)
            var("ADSL", "TRTSDT", "Date of First Exposure to Treatment", typ="integer", format="DATE9.", origin="Derived", method="MT.X"),
            var("ADSL", "RANDDT", "Date of Randomization", typ="integer", origin="Derived", method="MT.X"),
            var("ADSL", "TRTA", "Actual Treatment", length=20, origin="Derived", method="MT.X"),
            # ADLB: ABLFL allows N (494), PARAMCD value starts with _ (144), TRTA without TRTPGy: no 764
            var("ADLB", "USUBJID", "Unique Subject Identifier", origin="Predecessor", predecessor="ADSL.USUBJID"),
            var("ADLB", "PARAMCD", "Parameter Code", codelist="PARAMCD", origin="Assigned", comment="from LBTESTCD"),
            var("ADLB", "AVISIT", "Analysis Visit", length=20, origin="Derived", method="MT.X"),
            var("ADLB", "ABLFL", "Baseline Record Flag", length=1, codelist="NY", origin="Derived", method="MT.X"),
            var("ADLB", "TRTA", "Treatment Actual", length=20, origin="Predecessor", predecessor="ADSL.TRTA"),
            # ADAE: PARAM not allowed (254), TRTEMFL allows N (269)
            var("ADAE", "USUBJID", "Unique Subject Identifier", origin="Predecessor", predecessor="ADSL.USUBJID"),
            var("ADAE", "AESEQ", "Sequence Number", typ="integer", origin="Predecessor", predecessor="AE.AESEQ"),
            var("ADAE", "PARAM", "Parameter", length=40, origin="Assigned", comment="x"),
            var("ADAE", "TRTEMFL", "Treatment Emergent Analysis Flag", length=1, codelist="NY", origin="Derived", method="MT.X"),
        ],
        codelists=yn() + yn("NYU", ("N", "Y", "U")) + yn("PARAMCD", ("ALB", "_ALT")),
        methods=[{"ID": "MT.X", "Description": "derived"}],
    ))


def by_rule(result):
    out = {}
    for f in result.findings:
        out.setdefault(f.rule, []).append(f)
    return out


def test_planted_problems_are_found(tmp_path):
    res = validate(spec(tmp_path), RULES, "1.3")
    f = by_rule(res)
    assert [x.variable for x in f["ADCR-47"]] == ["SITEID"]
    assert [x.variable for x in f["ADCR-64"]] == ["TRT01A"]
    assert "allows U" in f["ADCR-23"][0].message
    assert f["ADCR-494"][0].dataset == "ADLB"
    assert f["ADCR-269"][0].dataset == "ADAE"
    assert [x.variable for x in f["ADCR-41"]] == ["RANDDT"]
    assert "_ALT" in f["ADCR-144"][0].message and "ALB," not in f["ADCR-144"][0].message
    assert f["ADCR-254"][0].dataset == "ADAE"
    assert f["ADCR-85"][0].variable == "TRTA"  # "Treatment Actual" vs ADSL "Actual Treatment"


def test_no_false_positives(tmp_path):
    f = by_rule(validate(spec(tmp_path), RULES, "1.3"))
    assert "ADCR-509" not in f  # TRTSDT has a fixed IG label
    assert "ADCR-764" not in f  # TRTAGy needs TRTPGy too
    # the ADSL USUBJID is not compared with itself, and ADLB's matching label is fine
    assert all(x.variable != "USUBJID" for x in f.get("ADCR-85", []))


def test_coverage_is_reported(tmp_path):
    res = validate(spec(tmp_path), RULES, "1.3")
    cov = {c.rule.id: c for c in res.coverage}
    assert cov["61"].outcome == "skipped" and "SDTM" in cov["61"].reason
    assert cov["154"].outcome == "data"
    assert cov["47"].outcome == "ran" and cov["47"].findings == 1


def test_flag_codelists(tmp_path):
    """The flag question: N in the codelist of a Y-or-null flag is an error; a Y-only
    codelist on a Y-or-N flag is a warning; a flag with no codelist is a warning."""
    rules = [compile_row(r) for r in [
        row(5, "A variable has a value that is not Y, N or null", "Variable with a suffix of FL"),
        row(24, "Value is not Y or N", "RANDFL is present", ADSL),
        row(269, "TRTEMFL is not equal to Y or null", cls=OCC),
        row(271, "FUPFL is not equal to Y or null", cls=OCC),
        row(494, "ABLFL is equal to N", cls=BDS),
    ]]
    s = read_excel(p21_workbook(
        tmp_path / "f.xlsx",
        datasets=[{"Dataset": "ADSL", "Description": "Subject-Level Analysis Dataset", "Class": ADSL, "Key Variables": "USUBJID"},
                  {"Dataset": "ADAE", "Description": "AE", "Class": OCC, "Key Variables": "USUBJID"},
                  {"Dataset": "ADAEX", "Description": "AE other", "Class": "ADAM OTHER", "Key Variables": "USUBJID"},
                  {"Dataset": "ADLB", "Description": "Labs", "Class": BDS, "Key Variables": "USUBJID"}],
        variables=[var("ADSL", "RANDFL", "Randomized Population Flag", length=1, codelist="YONLY", origin="Assigned", comment="x"),
                   var("ADSL", "SAFFL", "Safety Population Flag", length=1, codelist="NY", origin="Assigned", comment="x"),
                   var("ADAE", "TRTEMFL", "Treatment Emergent Analysis Flag", length=1, codelist="NY", origin="Assigned", comment="x"),
                   var("ADAE", "FUPFL", "Follow-up Flag", length=1, origin="Assigned", comment="x"),
                   var("ADAEX", "TRTEMFL", "Treatment Emergent Analysis Flag", length=1, codelist="NY", origin="Assigned", comment="x"),
                   var("ADLB", "ABLFL", "Baseline Record Flag", length=1, codelist="YONLY", origin="Assigned", comment="x")],
        codelists=yn() + yn("YONLY", ("Y",))))
    got = {(f.rule, f.dataset, f.variable): f for f in validate(s, rules, "1.3").findings}
    assert got[("ADCR-269", "ADAE", "TRTEMFL")].severity == "Error"
    assert got[("ADCR-24", "ADSL", "RANDFL")].severity == "Warning"  # Y only, but null not allowed
    assert got[("ADCR-271", "ADAE", "FUPFL")].severity == "Warning"  # no codelist to check
    assert ("ADCR-5", "ADAE", "FUPFL") not in got  # one 'no codelist' warning per variable
    assert ("ADCR-494", "ADLB", "ABLFL") not in got  # Y only is right for ABLFL
    assert not any(k[1:] == ("ADSL", "SAFFL") for k in got)  # Y/N is right for SAFFL
    assert ("SPC-I12", "ADAEX", "") in got  # OCCDS-like data classed OTHER: rules did not run


def test_ig_version_selects_rules(tmp_path):
    s = spec(tmp_path)
    # the same rule, stated differently per version: ABLFL Y-or-null (1.1) vs never N (1.3)
    rules = [compile_row(row(176, "ABLFL is not equal to Y or null", cls=BDS, ig=1.1)),
             compile_row(row(494, "ABLFL is equal to N", cls=BDS, ig=1.3))]
    assert {f.rule for f in validate(s, rules, "1.1").findings if f.rule.startswith("ADCR")} == {"ADCR-176"}
    assert {f.rule for f in validate(s, rules, "1.3").findings if f.rule.startswith("ADCR")} == {"ADCR-494"}


def test_version_must_exist_in_catalogue(tmp_path):
    import pytest
    with pytest.raises(ValueError, match="no ADaMIG 1.2 rule set"):
        validate(spec(tmp_path), RULES, "1.2")  # every test rule is a 1.3 rule
    with pytest.raises(ValueError, match="unknown ADaMIG version"):
        validate(spec(tmp_path), RULES, "2.0")


def test_declared_version_mismatch_is_reported(tmp_path):
    s = spec(tmp_path)  # the workbook's Study sheet declares 1.3
    s_rules = RULES + [compile_row(row(176, "ABLFL is not equal to Y or null", cls=BDS, ig=1.1))]
    f = [x for x in validate(s, s_rules, "1.1").findings if x.rule == "SPC-I13"]
    assert f and "declares ADaMIG 1.3" in f[0].message
    assert not [x for x in validate(s, s_rules, "1.3").findings if x.rule == "SPC-I13"]
