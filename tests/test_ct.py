"""Controlled Terminology checks against a small synthetic CT package."""
import json
import pickle

import pytest

from adam_preflight import ct as ctmod
from adam_preflight.api import validate
from adam_preflight.readers.excel import read_excel

from conftest import p21_workbook, var

CT_PACKAGE = {
    "date": "2025-03-28", "packages": ["sdtmct-2025-03-28"], "codelists": {
        "C66742": {"submission": "NY", "name": "No Yes Response", "extensible": False, "package": "sdtmct",
                   "terms": {"N": {"code": "C49487", "preferred": "No", "synonyms": ["No"]},
                             "Y": {"code": "C49488", "preferred": "Yes", "synonyms": ["Yes"]}}},
        "C66731": {"submission": "SEX", "name": "Sex", "extensible": False, "package": "sdtmct",
                   "terms": {"F": {"code": "C16576", "preferred": "Female", "synonyms": ["Female"]},
                             "M": {"code": "C20197", "preferred": "Male", "synonyms": ["Male"]}}},
        "C81224": {"submission": "DTYPE", "name": "Derivation Type", "extensible": True, "package": "adamct",
                   "terms": {"LOCF": {"code": "C81209", "preferred": "LOCF", "synonyms": []}}},
        "C66769": {"submission": "AESEV", "name": "Severity", "extensible": False, "package": "sdtmct",
                   "terms": {"MILD": {"code": "C41338", "preferred": "Mild", "synonyms": []}}},
    }}


@pytest.fixture
def ct(tmp_path, monkeypatch):
    monkeypatch.setenv("ADAM_PREFLIGHT_HOME", str(tmp_path / "home"))
    d = tmp_path / "home" / "ct"
    d.mkdir(parents=True)
    (d / "ct-2025-03-28.json").write_text(json.dumps(CT_PACKAGE))
    return ctmod.load("2025-03-28")


def cl(cid, terms, code="", term_codes=None):
    return [{"ID": cid, "Name": cid, "Data Type": "text", "Term": t, "NCI Codelist Code": code,
             "NCI Term Code": (term_codes or {}).get(t, "")} for t in terms]


def spec(tmp_path, codelists, extra_vars=()):
    path = p21_workbook(
        tmp_path / "s.xlsx",
        datasets=[{"Dataset": "ADSL", "Description": "Subject-Level Analysis Dataset",
                   "Class": "SUBJECT LEVEL ANALYSIS DATASET", "Key Variables": "USUBJID"},
                  {"Dataset": "ADLB", "Description": "Labs", "Class": "BASIC DATA STRUCTURE", "Key Variables": "USUBJID"}],
        variables=[var("ADSL", "USUBJID", "Unique Subject Identifier", origin="Assigned", comment="x"),
                   var("ADSL", "SEX", "Sex", length=1, codelist="SEXCL", origin="Assigned", comment="x"),
                   var("ADSL", "SAFFL", "Safety Population Flag", length=1, codelist="NY", origin="Assigned", comment="x"),
                   var("ADLB", "DTYPE", "Derivation Type", length=8, codelist="DTYPECL", origin="Assigned", comment="x"),
                   *extra_vars],
        codelists=codelists)
    # p21_workbook has no NCI columns; add them so the reader sees codes
    import openpyxl
    wb = openpyxl.load_workbook(path)
    ws = wb["Codelists"]
    ws.delete_rows(1, ws.max_row)
    ws.append(["ID", "Name", "NCI Codelist Code", "Data Type", "Term", "NCI Term Code"])
    for c in codelists:
        ws.append([c["ID"], c["Name"], c["NCI Codelist Code"], c["Data Type"], c["Term"], c["NCI Term Code"]])
    wb.save(path)
    return read_excel(path)


def rules_of(res):
    return {(f.rule, f.variable): f for f in res.findings}


def test_terms_against_ct(tmp_path, ct):
    s = spec(tmp_path,
             cl("SEXCL", ["F", "Male"]) +  # matched by SEX's standard binding; "Male" is CDISC's preferred term
             cl("NY", ["Y", "N", "y", "MAYBE"]) +  # matched by name; "y" is a case slip; MAYBE is not allowed
             cl("DTYPECL", ["LOCF", "WOCF2"], code="C81224"))  # extensible: a sponsor term is a warning
    got = rules_of(validate(s, None, "1.3", ct=ct))
    assert 'should be the CDISC submission value "M"' in got[("CT04", "SEXCL")].message
    assert got[("CT03", "NY")].severity == "Error" and '"y"' in got[("CT03", "NY")].message
    assert got[("CT01", "NY")].severity == "Error" and "MAYBE" in got[("CT01", "NY")].message
    assert got[("CT02", "DTYPECL")].severity == "Warning" and "WOCF2" in got[("CT02", "DTYPECL")].message


def test_codes_and_bindings(tmp_path, ct):
    s = spec(tmp_path,
             cl("SEXCL", ["F", "M"], code="C66731", term_codes={"F": "C99999"}) +
             cl("NY", ["Y", "N"], code="C12345") +  # a code CDISC CT does not have
             cl("DTYPECL", ["LOCF"], code="C81224"),
             extra_vars=[var("ADSL", "AESEV", "Severity", length=8, origin="Assigned", comment="x")])
    got = rules_of(validate(s, None, "1.3", ct=ct))
    assert ("CT07", "SEXCL") in got  # term code differs from CDISC's
    assert "C12345 is not in CDISC CT 2025-03-28" in got[("CT06", "NY")].message
    assert "AESEV (C66769)" in got[("CT08", "AESEV")].message  # bound codelist, none attached


def test_ct_version_handling(tmp_path, ct):
    s = spec(tmp_path, cl("SEXCL", ["F", "M"]) + cl("NY", ["Y", "N"]) + cl("DTYPECL", ["LOCF"]))
    s.ct_versions = {"SDTM": "2024-09-27"}
    got = rules_of(validate(s, None, "1.3", ct=ct))
    assert "declares SDTM CT 2024-09-27" in got[("SPC-I14", "")].message
    assert ("SPC-I15", "") in rules_of(validate(s, None, "1.3"))  # no CT chosen: said out loud
    assert ctmod.nearest("2025-03-27", ["2025-03-28", "2024-12-20"]) == "2025-03-28"
    assert ctmod.nearest("2025-06-01", ["2025-03-28"]) == ""


def test_executable_pickles_are_refused():
    class Evil:
        def __reduce__(self):
            return (print, ("pwned",))
    with pytest.raises(ValueError, match="executable pickle"):
        ctmod._safe_load(pickle.dumps(Evil()))
    assert ctmod._safe_load(pickle.dumps({"package": "x", "codelists": []}))["package"] == "x"
