from adam_preflight.api import validate
from adam_preflight.readers.excel import read_excel

from conftest import p21_workbook, var, yn


def findings(tmp_path, datasets, variables, **kw):
    s = read_excel(p21_workbook(tmp_path / "s.xlsx", datasets, variables, **kw))
    return validate(s, None, "1.3").findings


def rules(fs):
    return {(f.rule, f.dataset, f.variable) for f in fs}


DS = [{"Dataset": "ADSL", "Description": "Subject-Level Analysis Dataset",
       "Class": "SUBJECT LEVEL ANALYSIS DATASET", "Key Variables": "USUBJID, SUBJID"}]


def test_integrity(tmp_path):
    fs = findings(tmp_path, DS, [
        var("ADSL", "USUBJID", "Unique Subject Identifier", origin="Predecessor"),  # no predecessor
        var("ADSL", "SAFFL", "Safety Population Flag", length=1, codelist="YESNO", origin="Derived"),  # bad codelist, no method
        var("ADSL", "AGE", "Age", typ=""),  # no type
    ], codelists=yn())
    got = rules(fs)
    assert ("SPC-I08", "ADSL", "USUBJID") in got
    assert ("SPC-I05", "ADSL", "SAFFL") in got
    assert ("SPC-I07", "ADSL", "SAFFL") in got
    assert ("SPC-I04", "ADSL", "AGE") in got
    assert ("SPC-I03", "ADSL", "SUBJID") in got  # key not in dataset


def test_value_level_where_clause(tmp_path):
    ds = [{"Dataset": "ADLB", "Description": "Labs", "Class": "BASIC DATA STRUCTURE", "Key Variables": "USUBJID"}]
    fs = findings(tmp_path, ds, [
        var("ADLB", "USUBJID", "Unique Subject Identifier", origin="Assigned", comment="x"),
        var("ADLB", "PARAMCD", "Parameter Code", codelist="PARAMCD", origin="Assigned", comment="x"),
        var("ADLB", "AVAL", "Analysis Value", typ="float", origin="Derived", method="M"),
    ], codelists=yn("PARAMCD", ("ALT",)), methods=[{"ID": "M", "Description": "x"}],
        valuelevel=[{"Dataset": "ADLB", "Variable": "AVAL", "Where Clause": "WC1", "Data Type": "float", "Origin": "Derived", "Method": "M"}],
        whereclauses=[{"ID": "WC1", "Dataset": "ADLB", "Variable": "PARAMCD", "Comparator": "EQ", "Value": "AST"}])
    assert ("SPC-I10", "ADLB", "AVAL") in rules(fs)


def test_review_checks(tmp_path):
    ds = [{"Dataset": "ADAE", "Description": "AE", "Class": "OCCURRENCE DATA STRUCTURE", "Key Variables": "USUBJID"},
          {"Dataset": "ADQSA", "Description": "Q A", "Class": "BASIC DATA STRUCTURE", "Key Variables": "USUBJID"},
          {"Dataset": "ADQSB", "Description": "Q B", "Class": "BASIC DATA STRUCTURE", "Key Variables": "USUBJID"}]
    fs = findings(tmp_path, ds, [
        var("ADAE", "USUBJID", "Unique Subject Identifier", origin="Predecessor", predecessor="AE.USUBJID"),
        var("ADAE", "AESER", "Serious Event", length=1, codelist="NY", origin="Predecessor", predecessor="AE.AESER"),
        var("ADAE", "SERIOUS", "Serious Event", length=1, codelist="NY", origin="Derived", method="M"),
        var("ADAE", "ABLFL", "Baseline Record Flag", length=1, codelist="NY", origin="Derived", method="M"),
        var("ADQSA", "USUBJID", "Unique Subject Identifier", origin="Predecessor", predecessor="QS.USUBJID"),
        var("ADQSA", "AVALC", "Analysis Value (C)", length=8, origin="Derived", method="M"),
        var("ADQSB", "USUBJID", "Unique Subject Identifier", origin="Predecessor", predecessor="QS.USUBJID"),
        var("ADQSB", "AVAL", "Analysis Value", typ="float", origin="Derived",
            method="If PARAMCD = 'TOTAL' then sum of items 1-11 ignoring missing; if PARAMCD = 'ITEM' then QSSTRESN"),
    ], codelists=yn(), methods=[{"ID": "M", "Description": "x"}])
    got = rules(fs)
    assert ("SPC-R05", "ADAE", "SERIOUS") in got
    assert ("SPC-R05", "ADAE", "AESER") not in got  # SDTM variable copied as is
    assert ("SPC-R08", "ADAE", "ABLFL") in got  # BDS variable in OCCDS
    assert ("SPC-R04", "ADQSA", "AVALC") in got
    assert ("SPC-R01", "ADQSB", "AVAL") in got  # branches on PARAMCD: value-level metadata
    assert ("SPC-R12", "ADQSA", "") in got and ("SPC-R12", "ADQSB", "") in got  # two QS subsets, undocumented
