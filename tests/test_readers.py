from adam_preflight.readers.define_xml import read_define, read_sdtm_metadata
from adam_preflight.readers.excel import read_excel

from conftest import EXT, p21_workbook, var, yn


def test_define_pilot():
    s = read_define(str(EXT / "ADaM_define_CDISC_pilot3.xml"))
    assert s.ig_version == "1.1"
    assert list(s.datasets) == ["ADSL", "ADADAS", "ADLBC", "ADTTE", "ADAE"]
    assert s.datasets["ADSL"].adam_class == "ADSL"
    assert s.datasets["ADTTE"].subclass == "TTE"  # inferred from CNSR
    assert s.datasets["ADAE"].adam_class == "OTHER"
    assert s.datasets["ADLBC"].keys[:2] == ["USUBJID", "PARAMCD"]
    saffl = s.datasets["ADSL"].variables["SAFFL"]
    assert saffl.codelist == "CL.YN" and saffl.origin == "Derived" and saffl.method
    assert s.allowed_values(saffl) == ({"N", "Y"}, True)
    vl = s.value_level[0]
    assert (vl.dataset, vl.variable, vl.where[0].variable) == ("ADADAS", "AVAL", "PARAMCD")


def test_sdtm_metadata():
    sd = read_sdtm_metadata(str(EXT / "SDTM_define.xml"))
    assert "DM" in sd and sd["DM"]["USUBJID"].label == "Unique Subject Identifier"


def test_p21_workbook(tmp_path):
    path = p21_workbook(
        tmp_path / "spec.xlsx",
        datasets=[{"Dataset": "ADSL", "Description": "Subject-Level Analysis Dataset",
                   "Class": "SUBJECT LEVEL ANALYSIS DATASET", "Key Variables": "STUDYID, USUBJID"}],
        variables=[var("ADSL", "STUDYID", "Study Identifier", origin="Predecessor", predecessor="DM.STUDYID"),
                   var("ADSL", "SAFFL", "Safety Population Flag", length=1, codelist="NY", origin="Derived", method="MT.SAFFL"),
                   var("ADSL", "TRTSDT", "Date of First Exposure to Treatment", typ="integer", format="DATE9.")],
        codelists=yn(), methods=[{"ID": "MT.SAFFL", "Description": "Y if ITTFL=Y and dosed"}])
    s = read_excel(path)
    assert s.ig_version == "1.3"
    ds = s.datasets["ADSL"]
    assert ds.adam_class == "ADSL" and ds.keys == ["STUDYID", "USUBJID"]
    assert ds.variables["SAFFL"].method == "Y if ITTFL=Y and dosed"
    assert ds.variables["STUDYID"].predecessor == "DM.STUDYID"
    assert ds.variables["TRTSDT"].is_numeric and ds.variables["TRTSDT"].format == "DATE9."
    assert ds.variables["SAFFL"].row == "Variables!3"


def test_sponsor_template():
    """A non-P21 template: combined codelist/format column, predecessor in the comment
    column, methods by name, 'Date' meaning a SAS date, [MEDDRA] dictionaries."""
    s = read_excel(str(EXT / "mock_spec.xlsx"))
    adae = s.datasets["ADAE"]
    assert adae.variables["STUDYID"].predecessor == "AE.STUDYID"
    assert adae.variables["AEREL"].codelist == "NY"
    astdt = adae.variables["ASTDT"]
    assert astdt.data_type == "integer" and astdt.format.upper() == "DATE9."
    assert not adae.variables["AESTDTC"].is_numeric  # ISO text dates stay character
    assert s.codelists["[MEDDRA]"].external == "MEDDRA"
    assert s.datasets["ADDS"].adam_class == "BDS"
    assert any("listed twice" in w for w in s.warnings)
