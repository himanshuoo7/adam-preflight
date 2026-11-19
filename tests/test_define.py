"""Define-XML conformance rules on small hand-written defines."""
import os
from pathlib import Path

import pytest

from adam_preflight.api import validate
from adam_preflight.readers.define_xml import read_define

from conftest import EXT

HEAD = """<?xml version="1.0" encoding="UTF-8"?>
<ODM xmlns="http://www.cdisc.org/ns/odm/v1.3" xmlns:def="http://www.cdisc.org/ns/def/v2.1"
     xmlns:xlink="http://www.w3.org/1999/xlink" ODMVersion="1.3.2" FileType="Snapshot" FileOID="F"
     CreationDateTime="2026-01-01T00:00:00" def:Context="Submission">
 <Study OID="S"><GlobalVariables><StudyName>S</StudyName><StudyDescription>S</StudyDescription><ProtocolName>S</ProtocolName></GlobalVariables>
  <MetaDataVersion OID="MDV" Name="M" def:DefineVersion="2.1.0">
   <def:Standards>
    <def:Standard OID="STD.ADAMIG" Name="ADaMIG" Type="IG" Version="1.3" Status="Final"/>
    <def:Standard OID="STD.CT" Name="CDISC/NCI" Type="CT" PublishingSet="ADaM" Version="2025-03-28" Status="Final"/>
   </def:Standards>
"""
TAIL = "  </MetaDataVersion>\n </Study>\n</ODM>\n"

BAD = HEAD + """
   <ItemGroupDef OID="IG.ADSL" Name="ADSL" Repeating="No" IsReferenceData="No" SASDatasetName="ADSLX" Purpose="Tabulation"
                 def:StandardOID="STD.ADAMIG" def:ArchiveLocationID="LF.ADSL" Domain="ADSL">
    <Description><TranslatedText xml:lang="en">Subject-Level Analysis Dataset</TranslatedText></Description>
    <ItemRef ItemOID="IT.ADSL.USUBJID" Mandatory="Yes" OrderNumber="1" KeySequence="1"/>
    <ItemRef ItemOID="IT.ADSL.AGE" Mandatory="No"/>
    <ItemRef ItemOID="IT.ADSL.SAFFL" Mandatory="No" OrderNumber="3" MethodOID="MT.MISSING"/>
    <ItemRef ItemOID="IT.ADSL.GONE" Mandatory="No" OrderNumber="4"/>
    <def:Class Name="SUBJECT LEVEL ANALYSIS DATASET"/>
    <def:leaf ID="LF.ADSL" xlink:href="adsl.xpt"><def:title>adsl.xpt</def:title></def:leaf>
   </ItemGroupDef>
   <ItemDef OID="IT.ADSL.USUBJID" Name="USUBJID" DataType="text" Length="20">
    <Description><TranslatedText xml:lang="en">Unique Subject Identifier</TranslatedText></Description>
    <def:Origin Type="Predecessor"><Description><TranslatedText xml:lang="en">DM.USUBJID</TranslatedText></Description></def:Origin>
   </ItemDef>
   <ItemDef OID="IT.ADSL.AGE" Name="AGE" DataType="float">
    <Description><TranslatedText xml:lang="en">Age</TranslatedText></Description>
    <def:Origin Type="Derived"/>
   </ItemDef>
   <ItemDef OID="IT.ADSL.SAFFL" Name="SAFFL" DataType="text" Length="1">
    <Description><TranslatedText xml:lang="en">Safety Population Flag</TranslatedText></Description>
    <CodeListRef CodeListOID="CL.NOPE"/>
    <def:Origin Type="Derived"/>
   </ItemDef>
   <CodeList OID="CL.NY" Name="No Yes" DataType="text" SASFormatName="NY">
    <CodeListItem CodedValue="Y" Rank="1"><Decode><TranslatedText xml:lang="en">Yes</TranslatedText></Decode></CodeListItem>
    <CodeListItem CodedValue="N"><Decode><TranslatedText xml:lang="en">No</TranslatedText></Decode></CodeListItem>
   </CodeList>
   <MethodDef OID="MT.AGE" Name="Age" Type="Derivation"><Description><TranslatedText xml:lang="en">x</TranslatedText></Description></MethodDef>
""" + TAIL


def run(tmp_path, xml, monkeypatch):
    monkeypatch.setenv("ADAM_PREFLIGHT_HOME", str(tmp_path / "home"))  # no schemas set up
    p = tmp_path / "define.xml"
    p.write_text(xml)
    return validate(read_define(str(p)), None, "1.3")


def test_specification_rules(tmp_path, monkeypatch):
    res = run(tmp_path, BAD, monkeypatch)
    got = {f.rule for f in res.findings}
    assert res.define_version == "2.1"
    for rule in ("DEF-65",   # ItemRef to an ItemDef that does not exist
                 "DEF-74",   # MethodOID to a MethodDef that does not exist
                 "DEF-73",   # AGE is Derived but has no MethodOID
                 "DEF-151",  # CodeListRef to a missing CodeList
                 "DEF-110", "DEF-112",  # SASDatasetName differs from Name and from the file
                 "DEF-106", "DEF-252",  # ADaM: no Domain, Purpose Analysis
                 "DEF-238",  # an ItemRef without OrderNumber
                 "DEF-141", "DEF-145",  # float AGE: no Length, no SignificantDigits
                 "DEF-153",  # codelist with neither NCI alias nor IsNonStandard
                 "DEF-175",  # text codelist SAS format without $
                 "DEF-194",  # Rank on some items only
                 "DEF-209"):  # MethodDef Type not Computation/Imputation
        assert rule in got, rule
    assert "DEF-SCHEMA" in got  # schema not set up: said so, not silently skipped


def test_cdisc_pilot_define_is_clean_for_spec_rules(tmp_path, monkeypatch):
    monkeypatch.setenv("ADAM_PREFLIGHT_HOME", str(tmp_path / "home"))
    res = validate(read_define(str(EXT / "ADaM_define_CDISC_pilot3.xml")), None, "1.1")
    defs = sorted(f.rule for f in res.findings if f.rule.startswith("DEF-") and f.rule != "DEF-SCHEMA")
    assert defs == ["DEF-73"]  # the one real problem: ADSL.STUDYID Derived without a method


CDISC_PACKAGES = os.environ.get("ADAM_PREFLIGHT_DEFINE_PACKAGES")


@pytest.mark.skipif(not CDISC_PACKAGES, reason="set ADAM_PREFLIGHT_DEFINE_PACKAGES to the CDISC Define-XML packages folder")
def test_schema_validation(tmp_path, monkeypatch):
    from adam_preflight.definechecks import find_schemas, save_schemas
    monkeypatch.setenv("ADAM_PREFLIGHT_HOME", str(tmp_path / "home"))
    save_schemas(find_schemas(CDISC_PACKAGES))
    ok = validate(read_define(str(EXT / "ADaM_define_CDISC_pilot3.xml")), None, "1.1")
    assert ok.schema_valid is True
    p = tmp_path / "bad.xml"
    p.write_text(BAD.replace('<ItemRef ItemOID="IT.ADSL.AGE" Mandatory="No"/>', '<ItemRef ItemOID="IT.ADSL.AGE" Mandatory="Maybe"/>'))
    res = validate(read_define(str(p)), None, "1.3")
    schema = [f for f in res.findings if f.rule == "DEF-SCHEMA"]
    assert schema and any("Mandatory" in f.message for f in schema) and schema[0].location.startswith("line")


def test_ct_requirements_and_standard_labels(tmp_path, monkeypatch):
    xml = BAD.replace("Subject-Level Analysis Dataset</TranslatedText>", "Subject Level</TranslatedText>").replace(
        '<ItemRef ItemOID="IT.ADSL.GONE" Mandatory="No" OrderNumber="4"/>',
        '<ItemRef ItemOID="IT.ADSL.AGEU" Mandatory="No" OrderNumber="4"/>').replace(
        '<CodeList OID="CL.NY"',
        '<ItemDef OID="IT.ADSL.AGEU" Name="AGEU" DataType="text" Length="5">'
        '<Description><TranslatedText xml:lang="en">Age Unit</TranslatedText></Description>'
        '<def:Origin Type="Assigned"/></ItemDef>\n   <CodeList OID="CL.NY"')
    got = {f.rule: f for f in run(tmp_path, xml, monkeypatch).findings}
    assert "C66781" in got["DEF-149"].message  # AGEU must reference the CDISC AGEU codelist
    assert "Subject Level" in got["DEF-265"].message
    assert "Age Units" in got["DEF-266"].message  # IG label of AGEU
