import os
from pathlib import Path

import openpyxl
import pytest

HERE = Path(__file__).parent
EXT = HERE / "fixtures" / "external"
# The CDISC catalogue is not redistributable here; tests that need it run only when
# ADAM_PREFLIGHT_RULES points at the user's copy (the xlsx or a compiled json).
CATALOGUE = os.environ.get("ADAM_PREFLIGHT_RULES")


@pytest.fixture
def needs_catalogue():
    if not CATALOGUE or not Path(CATALOGUE).exists():
        pytest.skip("set ADAM_PREFLIGHT_RULES to the CDISC ADaM Conformance Rules workbook")
    return CATALOGUE


def p21_workbook(path, datasets, variables, codelists=(), valuelevel=(), whereclauses=(), methods=(), ig="1.3"):
    """A Pinnacle 21-style ADaM spec. variables: dicts keyed by P21 column names."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Study"
    ws.append(["Attribute", "Value"])
    ws.append(["StandardName", "ADaMIG"])
    ws.append(["StandardVersion", ig])
    sheets = {
        "Datasets": ["Dataset", "Description", "Class", "Structure", "Purpose", "Key Variables", "Comment"],
        "Variables": ["Order", "Dataset", "Variable", "Label", "Data Type", "Length", "Format", "Codelist",
                      "Origin", "Method", "Predecessor", "Comment"],
        "ValueLevel": ["Order", "Dataset", "Variable", "Where Clause", "Description", "Data Type", "Length",
                       "Codelist", "Origin", "Method"],
        "WhereClauses": ["ID", "Dataset", "Variable", "Comparator", "Value"],
        "Codelists": ["ID", "Name", "Data Type", "Order", "Term", "Decoded Value"],
        "Methods": ["ID", "Name", "Type", "Description", "Expression Context", "Expression Code"],
    }
    data = {"Datasets": datasets, "Variables": variables, "ValueLevel": valuelevel,
            "WhereClauses": whereclauses, "Codelists": codelists, "Methods": methods}
    for title, headers in sheets.items():
        s = wb.create_sheet(title)
        s.append(headers)
        for rec in data[title]:
            s.append([rec.get(h, "") for h in headers])
    wb.save(path)
    return str(path)


def var(ds, name, label, typ="text", length=8, **kw):
    d = {"Dataset": ds, "Variable": name, "Label": label, "Data Type": typ, "Length": length}
    d.update({k.replace("_", " ").title(): v for k, v in kw.items()})
    return d


def yn(cid="NY", terms=("N", "Y")):
    return [{"ID": cid, "Name": cid, "Data Type": "text", "Term": t} for t in terms]


@pytest.fixture(autouse=True)
def isolated_home(tmp_path_factory, monkeypatch):
    """Tests never read the developer's ~/.adam-preflight (setup paths, CT cache)."""
    monkeypatch.setenv("ADAM_PREFLIGHT_HOME", str(tmp_path_factory.mktemp("home")))
