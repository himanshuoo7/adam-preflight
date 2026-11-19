"""Template compilation, using rows phrased the way the CDISC catalogue phrases them."""
from adam_preflight.catalogue import compile_row
from adam_preflight.patterns import instantiate, matches


def row(rid, text, cond="", cls="ALL", var="", ig=1.3, sub=None):
    return {"Rule ID": rid, "Rule ID Version (represents any change to the rule)": 1,
            "Rule Set (Generally IG Version, OCCDS v1.0, ADNCA v1.0)": ig, "Class": cls, "Subclass": sub,
            "Variable or Item": var, "Rule (Failure Criteria)": text, "Condition (Failure)": cond,
            "Implementation Guide (Cited document)": "ADaMIG v1.3", "Cited Section": "3.2"}


def test_patterns_capture_and_fill():
    assert matches("TRTxxP", ["TRT01P", "TRT1P", "TRT01PN"]) == [("TRT01P", {"xx": "01"})]
    assert [n for n, _ in matches("*FL", ["SAFFL", "AVAL", "ANL01FL"])] == ["SAFFL", "ANL01FL"]
    assert matches("*GRyN", ["AGEGR1N"]) == [("AGEGR1N", {"star": "AGE", "y": "1"})]
    assert instantiate("*GRy", {"star": "AGE", "y": "1"}) == "AGEGR1"
    assert instantiate("TRT{xx-1}P", {"xx": "03"}) == "TRT02P"
    assert instantiate("PxxSw", {"xx": "01"}) == "P01Sw"  # w stays a placeholder


def test_dependent_presence():
    r = compile_row(row(64, "TRTxxA is not present", "TRTxxAN is present", "SUBJECT LEVEL ANALYSIS DATASET"))
    assert (r.status, r.kind) == ("spec", "present")
    assert r.params == {"targets": ["TRTxxA"], "when": {"kind": "vars", "pats": ["TRTxxAN"], "mode": "any"}}
    assert r.classes == ["ADSL"] and r.ig == "1.3" and r.ref == "ADCR-64"


def test_group_absence_reads_as_none_present():
    r = compile_row(row(160, "AWLO and AWHI are not present", "AWU is present", "BASIC DATA STRUCTURE"))
    assert r.params["targets"] == ["AWLO", "AWHI"]
    assert "none of" in r.note


def test_sdtm_condition_needs_sdtm():
    r = compile_row(row(61, "Neither TRTSDT or TRTSDTM are present", "SDTM.EX is present"))
    assert r.status == "spec+sdtm" and r.params["when"] == {"kind": "sdtm_domain", "domain": "EX"}


def test_index_floor_condition():
    r = compile_row(row(81, "TRT{xx-1}P is not present", "TRTxxP is present and xx is greater than 01"))
    assert r.params["when"]["min"] == {"xx": 2}


def test_allowed_and_forbidden_values():
    r = compile_row(row(269, "TRTEMFL is not equal to Y or null", cls="OCCURRENCE DATA STRUCTURE"))
    assert (r.kind, r.params["values"], r.params["null_ok"]) == ("allowed_values", ["Y"], True)
    r = compile_row(row(23, "Value is not Y or N", "SAFFL is present"))
    assert (r.params["pat"], r.params["values"], r.params["null_ok"]) == ("SAFFL", ["Y", "N"], False)
    r = compile_row(row(494, "ABLFL is equal to N"))
    assert (r.kind, r.params) == ("forbidden_value", {"pat": "ABLFL", "values": ["N"]})
    r = compile_row(row(39, "Value that is not within Controlled Terminology for DATEFL", "Variable with a suffix of DTF is present"))
    assert r.params["pat"] == "*DTF" and r.params["values"] == ["D", "M", "Y"]


def test_label_format_and_type_rules():
    assert compile_row(row(503, '*DT does not contain "Date" in the label')).params == {"pat": "*DT", "text": "Date"}
    r = compile_row(row(41, "Variable does not have a date format", "Numeric variable with a suffix of DT"))
    assert r.kind == "format_kind" and r.params["kind"] == "date"
    r = compile_row(row(58, "A variable is not a numeric variable", var="*DT"))
    assert r.kind == "numeric" and r.params["pat"] == "*DT"


def test_variable_column_condition_is_kept():
    # rule 764: the IG requires TRTAGy only when TRTPGy *and* TRTA are present
    r = compile_row(row(764, "TRTAGy is not present", "TRTA is present", "BASIC DATA STRUCTURE",
                        var="TRTPGy where y is an integer [1-99, not zero-padded]"))
    assert r.params["when"] == {"kind": "vars", "pats": ["TRTPGy", "TRTA"], "mode": "all"}


def test_data_rules_compile_to_data_kinds():
    r = compile_row(row(154, "Within a given PARAMCD for a subject, more than one record has ABLFL equal to Y",
                        "BASETYPE is not present"))
    assert (r.status, r.kind) == ("data", "d_one_baseline")
    r = compile_row(row(447, "AVISIT is not populated", "AVISITN is populated"))
    assert (r.status, r.kind, r.params["when"]) == ("data", "d_populated", ["AVISITN"])
    r = compile_row(row(769, "There is more than one value of AESEV for a given value of AESEVN",
                        "On rows where both AESEV and AESEVN are both populated."))
    assert r.kind == "d_one_value" and r.params["a"] == "AESEV" and r.params["when"] == ["AESEV", "AESEVN"]
    r = compile_row(row(225, "PCHG is not equal to ((AVAL - BASE)/BASE)*100", "PCHG is populated."))
    assert r.kind == "d_arith" and r.params["op"] == "pct"
    r = compile_row(row(999, "Something nobody wrote a template for", ""))
    assert r.status == "unsupported" and not r.kind


def test_ig_versions_normalise():
    assert compile_row(row(1, "ADSL dataset does not exist", ig=1)).ig == "1.0"
    assert compile_row(row(1, "ADSL dataset does not exist", ig=1.1000000000000001)).ig == "1.1"
