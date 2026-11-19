"""Checks against the bundled ADaM standard metadata (no catalogue needed)."""
from adam_preflight.api import validate
from adam_preflight.catalogue import compile_row
from adam_preflight.model import Dataset
from adam_preflight.readers.excel import read_excel
from adam_preflight.standards import lookup, standard_variables

from conftest import p21_workbook, var, yn
from test_catalogue import row

ADSL, BDS = "SUBJECT LEVEL ANALYSIS DATASET", "BASIC DATA STRUCTURE"


def test_bundled_metadata():
    bds = standard_variables("1.3", Dataset(name="ADLB", adam_class="BDS"))
    assert bds["ABLFL"]["values"] == ["Y"] and bds["PARAMCD"]["core"] == "Req"
    assert lookup(bds, "ANL01FL")[0] == "ANLzzFL"
    adsl = standard_variables("1.3", Dataset(name="ADSL", adam_class="ADSL"))
    assert adsl["SAFFL"]["values"] == ["Y", "N"] and adsl["SEX"]["codelists"] == ["C66731"]
    tte = standard_variables("1.3", Dataset(name="ADTTE", adam_class="BDS", subclass="TTE"))
    assert "CNSR" in tte  # TTE variables come from the ADaM TTE document
    assert standard_variables("1.1", Dataset(name="ADSL", adam_class="ADSL"))["SAFFL"]["label"] == "Safety Population Flag"


def spec(tmp_path):
    return read_excel(p21_workbook(
        tmp_path / "s.xlsx",
        datasets=[{"Dataset": "ADSL", "Description": "Subject-Level Analysis Dataset", "Class": ADSL, "Key Variables": "USUBJID"},
                  {"Dataset": "ADLB", "Description": "Labs", "Class": BDS, "Key Variables": "USUBJID"}],
        variables=[
            var("ADSL", "USUBJID", "Unique Subject Identifier", origin="Assigned", comment="x"),
            var("ADSL", "SAFFL", "Safety Population Flag", length=1, codelist="NY", origin="Assigned", comment="x"),
            var("ADSL", "AGE", "Age", typ="text", origin="Assigned", comment="x"),  # IG: Num
            var("ADSL", "BMIBL", "Baseline BMI", typ="float", origin="Derived", method="M"),  # sponsor variable
            var("ADLB", "USUBJID", "Unique Subject Identifier", origin="Assigned", comment="x"),
            var("ADLB", "PARAMCD", "Parameter Code", origin="Assigned", comment="x"),
            var("ADLB", "AVAL", "Analysis Value", typ="float", origin="Derived", method="M"),
            var("ADLB", "ONTRTFL", "On Treatment Record Flag", length=1, codelist="NY", origin="Derived", method="M"),
            var("ADLB", "SAFFL", "Safety Population Flag", length=1, codelist="NY", origin="Predecessor", predecessor="ADSL.SAFFL"),
            var("ADLB", "BMIBL", "Baseline BMI", typ="float", origin="Predecessor", predecessor="ADSL.BMIBL"),
        ],
        codelists=yn(), methods=[{"ID": "M", "Description": "x"}]))


def test_ig_checks(tmp_path):
    res = validate(spec(tmp_path), None, "1.3")
    got = {(f.rule, f.dataset, f.variable): f for f in res.findings}
    # ONTRTFL: no catalogue rule for 1.3, but the IG lists only Y
    assert "IG lists only Y" in got[("SPC-G04", "ADLB", "ONTRTFL")].message
    assert ("SPC-G04", "ADSL", "SAFFL") not in got  # Y/N is the IG list for SAFFL
    assert ("SPC-G02", "ADSL", "AGE") in got  # text vs IG Num
    assert ("SPC-G03", "ADSL", "STUDYID") in got and ("SPC-G03", "ADLB", "PARAM") in got  # Req, missing
    assert res.nonstandard["ADSL"] == ["BMIBL"]
    assert res.nonstandard["ADLB"] == []  # SAFFL and BMIBL are ADSL copies


def test_catalogue_rule_wins_over_ig_duplicate(tmp_path):
    rules = [compile_row(row(198, "AVAL is not present and AVALC is not present", cls=BDS)),
             compile_row(row(88, "STUDYID is not present", cls="ALL"))]
    res = validate(spec(tmp_path), rules, "1.3")
    studyid = [f.rule for f in res.findings if f.dataset == "ADSL" and f.variable == "STUDYID"]
    assert studyid == ["ADCR-88"]  # SPC-G03 dropped: same variable, same topic, official rule kept


def test_aval_or_avalc_is_enough_in_adamig_10(tmp_path):
    res = validate(spec(tmp_path), None, "1.0")
    assert not [f for f in res.findings if f.rule == "SPC-G03" and f.variable in ("AVAL", "AVALC")]
