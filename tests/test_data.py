"""The dataset stage: readers, data rules, value and consistency checks."""
import json
import math
import os
import struct
from pathlib import Path

import pytest

from adam_preflight.api import validate
from adam_preflight.catalogue import compile_row
from adam_preflight.data import Table, VarMeta, read_csv_table, read_data, read_dataset_json, read_xpt
from adam_preflight.datacheck import spec_from_tables
from adam_preflight.readers.excel import read_excel

from conftest import p21_workbook, var, yn
from test_catalogue import row

ADSL, BDS, OCC = "SUBJECT LEVEL ANALYSIS DATASET", "BASIC DATA STRUCTURE", "OCCURRENCE DATA STRUCTURE"


# ---------------------------------------------------------------- an XPT v5 writer, for round trips

def _ibm(x):
    if x is None:
        return b"." + b"\x00" * 7
    if isinstance(x, str):  # special missing ".A"
        return x[1:].encode() + b"\x00" * 7
    if x == 0:
        return b"\x00" * 8
    sign = 0x80 if x < 0 else 0
    x = abs(x)
    e = 0
    while x >= 1:
        x /= 16
        e += 1
    while x < 1 / 16:
        x *= 16
        e -= 1
    frac = int(round(x * 2 ** 56))
    return bytes([sign | (e + 64)]) + frac.to_bytes(7, "big")


def write_xpt(path, name, label, cols):
    """cols: list of (name, label, 'Num'|'Char', length, format, values)."""
    rec = lambda s: s.ljust(80).encode("latin-1")[:80]
    out = [rec("HEADER RECORD*******LIBRARY HEADER RECORD!!!!!!!000000000000000000000000000000"),
           rec("SAS     SAS     SASLIB  9.4     X64_7PRO" + " " * 24 + "01JAN26:00:00:00"), rec("01JAN26:00:00:00"),
           rec("HEADER RECORD*******MEMBER  HEADER RECORD!!!!!!!000000000000000001600000000140"),
           rec("HEADER RECORD*******DSCRPTR HEADER RECORD!!!!!!!000000000000000000000000000000"),
           rec(f"SAS     {name:<8}SASDATA 9.4     X64_7PRO" + " " * 24 + "01JAN26:00:00:00"),
           ("01JAN26:00:00:00" + " " * 16 + f"{label:<40}" + " " * 8).encode("latin-1"),
           rec(f"HEADER RECORD*******NAMESTR HEADER RECORD!!!!!!!000000{len(cols):04d}00000000000000000000")]
    names, pos = b"", 0
    for i, (n, lab, typ, ln, fmt, _) in enumerate(cols):
        fname, fl = (fmt.rstrip(".0123456789"), int("".join(ch for ch in fmt.split(".")[0] if ch.isdigit()) or 0)) if fmt else ("", 0)
        ns = struct.pack(">hhhh", 1 if typ == "Num" else 2, 0, ln, i + 1) + n.ljust(8).encode() + lab.ljust(40).encode() + \
            fname.ljust(8).encode() + struct.pack(">hhh", fl, 0, 0) + b"\x00\x00" + b" " * 8 + struct.pack(">hhi", 0, 0, pos)
        names += ns.ljust(140, b"\x00")
        pos += ln
    out.append(names + b" " * ((80 - len(names) % 80) % 80))
    out.append(rec("HEADER RECORD*******OBS     HEADER RECORD!!!!!!!000000000000000000000000000000"))
    body = b""
    for r in range(len(cols[0][5])):
        for n, lab, typ, ln, fmt, vals in cols:
            v = vals[r]
            body += _ibm(v)[:ln] if typ == "Num" else (v or "").ljust(ln).encode("latin-1")[:ln]
    out.append(body + b" " * ((80 - len(body) % 80) % 80))
    Path(path).write_bytes(b"".join(out))


def test_xpt_round_trip(tmp_path):
    p = tmp_path / "adsl.xpt"
    write_xpt(p, "ADSL", "Subject-Level Analysis Dataset", [
        ("USUBJID", "Unique Subject Identifier", "Char", 11, "", ["01-001", "01-002", "01-003"]),
        ("AGE", "Age", "Num", 8, "", [71.0, None, -2.5]),
        ("TRTSDT", "Date of First Exposure to Treatment", "Num", 8, "DATE9.", [19725.0, ".A", 0.0]),
        ("SAFFL", "Safety Population Flag", "Char", 1, "", ["Y", "", "N"]),
    ])
    t = read_xpt(str(p))[0]
    assert (t.name, t.label, t.nrows) == ("ADSL", "Subject-Level Analysis Dataset", 3)
    assert t.col("AGE") == [71.0, None, -2.5] and t.col("TRTSDT") == [19725.0, None, 0.0]  # .A is missing
    assert t.col("SAFFL") == ["Y", None, "N"]
    assert (t.meta["TRTSDT"].type, t.meta["TRTSDT"].format, t.meta["SAFFL"].length) == ("Num", "DATE9.", 1)


def test_dataset_json_and_csv(tmp_path):
    j = tmp_path / "adsl.json"
    j.write_text(json.dumps({"datasetJSONVersion": "1.1.0", "name": "ADSL", "label": "Subject-Level Analysis Dataset",
                             "columns": [{"itemOID": "IT.USUBJID", "name": "USUBJID", "label": "Unique Subject Identifier", "dataType": "string", "length": 11},
                                         {"itemOID": "IT.AGE", "name": "AGE", "label": "Age", "dataType": "integer"}],
                             "rows": [["01-001", 71], ["01-002", None]]}))
    t = read_dataset_json(str(j))
    assert t.col("AGE") == [71.0, None] and t.meta["AGE"].type == "Num" and t.label == "Subject-Level Analysis Dataset"
    c = tmp_path / "adlb.csv"
    c.write_text("USUBJID,AVAL,PARAMCD\n01-001,1.5,ALT\n01-002,,AST\n")
    t = read_csv_table(str(c))
    assert t.name == "ADLB" and t.col("AVAL") == [1.5, None] and t.meta["PARAMCD"].type == "Char"
    assert set(read_data([str(tmp_path)])) == {"ADSL", "ADLB"}


# ---------------------------------------------------------------- data rules

def table(name, **cols):
    t = Table(name=name)
    for n, vals in cols.items():
        t.columns[n] = vals
        num = any(isinstance(v, float) for v in vals)
        t.meta[n] = VarMeta(n, n, "Num" if num else "Char", 8 if num else max(len(v or "") for v in vals) or 1)
    return t


DATA_RULES = [compile_row(r) for r in [
    row(76, "There is more than one value of TRTxxPN for a given value of TRTxxP", cls=ADSL),
    row(447, "AVISIT is not populated", "AVISITN is populated", BDS),
    row(181, "BASE is not equal to AVAL where ABLFL is equal to Y for a given value of PARAMCD for a subject",
        "BASETYPE is not present and BASE is populated", BDS),
    row(155, "Within a given PARAMCD for a subject, more than one record has ABLFL equal to Y", "BASETYPE is not present", BDS),
    row(223, "CHG is not equal to AVAL - BASE", "CHG is populated.", BDS),
    row(225, "PCHG is not equal to ((AVAL - BASE)/BASE)*100", "PCHG is populated.", BDS),
    row(256, "The values of USUBJID are not present in ADSL", "USUBJID is present"),
    row(591, "A variable in the ADaM IG and a variable in ADSL with the same name do not have identical values of USUBJID",
        "A variable is present in ADSL with the same name as a variable present in ADaM IG"),
    row(46, "Variable has a value of zero", "Variable with a suffix of DY"),
    row(23, "Value is not Y or N", "SAFFL is present", ADSL),
    row(898, "A value of AD*.--SEQ is not a value of --.--SEQ", "USUBJID is present"),
]]


def data_findings(tables, sdtm=None):
    res = validate(spec_from_tables(tables, "t (datasets)"), DATA_RULES, "1.3", "CDISC ADaM Conformance Rules v5.0",
                   data=tables, sdtm_data=sdtm)
    return {(f.rule, f.dataset, f.variable): f for f in res.findings if f.location == "data"}, res


def test_data_rules_on_tables():
    adsl = table("ADSL", USUBJID=["S1", "S2", "S3"], TRT01P=["A", "A", "B"], TRT01PN=[1.0, 2.0, 3.0],
                 SAFFL=["Y", None, "N"], SEX=["F", "M", "F"])
    adlb = table("ADLB", USUBJID=["S1", "S1", "S2", "S9"], PARAMCD=["ALT"] * 4, AVISIT=["Baseline", None, "Baseline", "Week 2"],
                 AVISITN=[0.0, 2.0, 0.0, 2.0], AVAL=[10.0, 13.0, 8.0, 5.0], BASE=[10.0, 10.0, 9.0, 5.0],
                 ABLFL=["Y", None, "Y", "Y"], CHG=[0.0, 3.0, None, 1.0], PCHG=[0.0, 30.0, None, 0.0],
                 ADY=[1.0, 0.0, 1.0, 15.0], SEX=["F", "F", "F", "F"], LBSEQ=[1.0, 2.0, 1.0, 7.0])
    lb = table("LB", USUBJID=["S1", "S1", "S2", "S9"], LBSEQ=[1.0, 2.0, 1.0, 1.0])
    got, res = data_findings({"ADSL": adsl, "ADLB": adlb}, {"LB": lb})
    assert "A: TRT01PN = 1, 2" in got[("ADCR-76", "ADSL", "TRT01PN")].message
    assert got[("ADCR-447", "ADLB", "AVISIT")].message.startswith("1 record")
    assert "BASE 9 vs AVAL 8" in got[("ADCR-181", "ADLB", "BASE")].message
    assert ("ADCR-223", "ADLB", "CHG") in got  # S9: AVAL - BASE = 0, CHG = 1
    assert ("ADCR-225", "ADLB", "PCHG") not in got  # 30.0 = (13-10)/10*100; 0 = 0
    assert "S9" in got[("ADCR-256", "ADLB", "USUBJID")].message
    assert "SEX" == got[("ADCR-591", "ADLB", "SEX")].variable  # S2 is M in ADSL, F in ADLB
    assert ("ADCR-46", "ADLB", "ADY") in got
    assert "(null)" in got[("ADCR-23", "ADSL", "SAFFL")].message  # population flags cannot be null
    assert "LBSEQ 7 is not in SDTM LB" in got[("ADCR-898", "ADLB", "LBSEQ")].message
    assert all(c.outcome in ("ran", "skipped") for c in res.coverage)


def test_rounded_values_are_not_errors():
    adlb = table("ADLB", USUBJID=["S1"], PARAMCD=["ALT"], AVAL=[10.0], BASE=[3.0], CHG=[7.0], PCHG=[233.33])
    got, _ = data_findings({"ADLB": adlb})
    assert ("ADCR-225", "ADLB", "PCHG") not in got  # 233.333... stored to 2 decimals


def test_values_and_consistency_against_spec(tmp_path):
    spec = read_excel(p21_workbook(
        tmp_path / "s.xlsx",
        datasets=[{"Dataset": "ADLB", "Description": "Labs", "Class": BDS, "Key Variables": "USUBJID, PARAMCD"}],
        variables=[var("ADLB", "USUBJID", "Unique Subject Identifier", length=5, origin="Assigned", comment="x"),
                   var("ADLB", "PARAMCD", "Parameter Code", codelist="PCD", origin="Assigned", comment="x"),
                   var("ADLB", "AVALC", "Analysis Value (C)", length=8, origin="Derived", method="M"),
                   var("ADLB", "GONE", "In spec only", origin="Assigned", comment="x")],
        codelists=yn("PCD", ("ALT", "AST")) + yn("POSNEG", ("POS", "NEG")),
        methods=[{"ID": "M", "Description": "x"}],
        valuelevel=[{"Dataset": "ADLB", "Variable": "AVALC", "Where Clause": "WC", "Data Type": "text", "Codelist": "POSNEG"}],
        whereclauses=[{"ID": "WC", "Dataset": "ADLB", "Variable": "PARAMCD", "Comparator": "EQ", "Value": "AST"}]))
    adlb = table("ADLB", USUBJID=["S1", "S1", "TOOLONG"], PARAMCD=["ALT", "ALT", "CRP"], AVALC=["HIGH", "HIGH", "POS"],
                 EXTRA=["x", "y", "z"])
    adlb.columns["PARAMCD"][2] = "AST"
    adlb.columns["AVALC"][2] = "MAYBE"
    res = validate(spec, None, "1.3", data={"ADLB": adlb})
    got = {(f.rule, f.variable): f for f in res.findings if f.location == "data"}
    assert "MAYBE" in got[("SPC-V01", "AVALC")].message and "PARAMCD EQ AST" in got[("SPC-V01", "AVALC")].message
    assert "HIGH" not in got[("SPC-V01", "AVALC")].message  # ALT rows are outside the where clause
    assert ("SPC-X02", "EXTRA") in got and ("SPC-X02", "GONE") in got
    assert "TOOLONG" not in got[("SPC-X04", "USUBJID")].message and "7 characters" in got[("SPC-X04", "USUBJID")].message
    assert ("SPC-X06", "") in got  # S1/ALT twice


PILOT = os.environ.get("ADAM_PREFLIGHT_PILOT_DATA")


@pytest.mark.skipif(not PILOT, reason="set ADAM_PREFLIGHT_PILOT_DATA to the CDISC pilot datasets folder (adam/, sdtm/)")
def test_pilot_planted_errors(needs_catalogue):
    from adam_preflight.catalogue import load_catalogue
    data = read_data([os.path.join(PILOT, "adam")])
    sdtm = read_data([os.path.join(PILOT, "sdtm")])
    for t in data.values():
        if t.name == "ADSL":
            t.col("TRT01PN")[0] = 99.0
            t.col("AGE")[2] = 150.0
        if t.name == "ADAE":
            t.col("AESEQ")[0] = 9999.0
            t.col("ASTDY")[3] = 0.0
    res = validate(spec_from_tables(data, "pilot (datasets)"), load_catalogue(needs_catalogue), "1.1",
                   data=data, sdtm_data=sdtm)
    rules = {(f.rule, f.dataset, f.variable) for f in res.findings if f.location == "data"}
    for want in [("ADCR-717", "ADSL", "TRT01PN"), ("ADCR-204", "ADSL", "AGE"), ("ADCR-898", "ADAE", "AESEQ"),
                 ("ADCR-46", "ADAE", "ASTDY"), ("ADCR-269", "ADAE", "TRTEMFL")]:
        assert want in rules, want
