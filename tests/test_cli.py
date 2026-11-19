import json

import openpyxl

from adam_preflight.cli import main

from conftest import EXT

PILOT = str(EXT / "ADaM_define_CDISC_pilot3.xml")
SDTM = str(EXT / "SDTM_define.xml")


def test_builtin_only_report(tmp_path, monkeypatch):
    monkeypatch.delenv("ADAM_PREFLIGHT_RULES", raising=False)
    out = tmp_path / "r.xlsx"
    code = main(["validate", PILOT, "--ig", "1.1", "-o", str(out), "--fail-on", "never"])
    assert code == 0
    wb = openpyxl.load_workbook(out)
    assert wb.sheetnames == ["Summary", "Findings", "Non-standard Variables", "Rule Coverage"]


def test_pilot_with_catalogue(tmp_path, needs_catalogue):
    out = tmp_path / "r.json"
    code = main(["validate", PILOT, "--rules", needs_catalogue, "--sdtm-define", SDTM, "--ig", "1.1", "-o", str(out)])
    assert code == 1  # the pilot has real errors
    d = json.load(open(out))
    hits = {(f["rule"], f["dataset"], f["variable"]) for f in d["findings"]}
    # real problems in the public pilot define
    assert ("ADCR-2", "ADAE", "USUBJID") in hits  # label "Unique Subject Identified"
    assert ("ADCR-144", "ADLBC", "PARAMCD") in hits  # PARAMCD codelist has "_ALB"
    # rules that must not fire
    assert not any(r == "ADCR-509" and v == "TRTSDT" for r, _, v in hits)
    assert not any(r == "ADCR-764" for r, _, _ in hits)
    assert d["ig"] == "1.1"


class _Input:
    def __init__(self, lines, tty=True):
        self.lines, self.tty = list(lines), tty

    def isatty(self):
        return self.tty

    def readline(self):
        return self.lines.pop(0) + "\n" if self.lines else ""


def test_version_is_never_assumed(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("ADAM_PREFLIGHT_RULES", raising=False)
    monkeypatch.setattr("sys.stdin", _Input([], tty=False))  # a pipeline: no one to ask
    assert main(["validate", PILOT]) == 2
    err = capsys.readouterr().err
    assert "--ig" in err and "declares 1.1" in err


def test_version_prompt(capsys):
    import io
    from adam_preflight.cli import ask_version
    out = io.StringIO()
    assert ask_version("1.1", ["1.0", "1.1", "1.2", "1.3"], None, _Input([""]), out) == "1.1"  # Enter = declared
    assert ask_version("1.1", ["1.0", "1.1", "1.2", "1.3"], None, _Input(["1.3"]), out) == "1.3"
    assert ask_version("", ["1.2", "1.3"], None, _Input(["", "9", "1.2"]), out) == "1.2"  # no default: must answer
    assert ask_version("", ["1.3"], None, _Input([], tty=False), out) == ""
    assert "declared in the spec" in out.getvalue()


def test_rules_command(capsys, needs_catalogue):
    assert main(["rules", needs_catalogue]) == 0
    assert "ADaMIG 1.3: spec" in capsys.readouterr().out
