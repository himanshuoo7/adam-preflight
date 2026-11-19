"""Write a Result as an Excel workbook, JSON, or a console summary."""
from __future__ import annotations

import json
import os
from collections import Counter
from dataclasses import asdict
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import __version__
from .engine import Result

_SEV_FILL = {"Error": "F8D7DA", "Warning": "FFF3CD", "Notice": "E2E8F0"}
_HEAD = PatternFill("solid", fgColor="1F2937")


def _sheet(ws, headers, rows, widths):
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = _HEAD
        c.alignment = Alignment(vertical="center")
    for r in rows:
        ws.append(r)
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(rows) + 1}"
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")


def _define_line(result: Result) -> str:
    if not result.define_version:
        return "not a define.xml input"
    from .definechecks import NEEDS_DATA, SCHEMA_RULES, SDTM_ONLY, VIA_CT, implemented_rules
    schema = {True: "passed", False: "failed"}.get(result.schema_valid, "not run (schemas not set up)")
    return (f"v{result.define_version}: XSD schema ({SCHEMA_RULES} rules) {schema}; {len(implemented_rules())} specification "
            f"rules checked; {len(VIA_CT)} via the CT checks; {len(SDTM_ONLY)} SDTM/SEND-only; {len(NEEDS_DATA)} need dataset values")


def _regulator_line(result: Result) -> str:
    reject = sum(1 for f in result.findings if "(Reject)" in f.regulators)
    fda = sum(1 for f in result.findings if f.rule.startswith("FDA-TRC"))
    pm = (f"{result.pmda}: {reject} finding(s) PMDA rejects a submission for" if result.pmda
          else "PMDA rules not loaded ('adam-preflight setup')")
    return pm + f"; FDA: {fda} technical-rejection finding(s), plus FDA conformance-guide expectations (FDA-TCG)"


def counts(result: Result) -> dict:
    sev = Counter(f.severity for f in result.findings)
    cov = Counter(c.outcome for c in result.coverage)
    return {"findings": dict(sev), "rules": dict(cov)}


def write_xlsx(result: Result, path: str) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    spec = result.spec
    c = counts(result)
    rows = [
        ("Spec", os.path.basename(spec.source)),
        ("ADaMIG version applied", result.ig + " (chosen by the user)"),
        ("ADaMIG version the spec declares", spec.ig_version or "not declared"),
        ("Conformance rules", result.catalogue or "not loaded (built-in checks only)"),
        ("Controlled Terminology", result.ct or "not checked"),
        ("Define-XML", _define_line(result)),
        ("Regulators", _regulator_line(result)),
        ("SDTM metadata", "provided" if spec.sdtm is not None else "not provided (SDTM-dependent rules skipped)"),
        ("Run at", datetime.now().strftime("%Y-%m-%d %H:%M")),
        ("Tool", f"ADaM Preflight {__version__}"),
        ("", ""),
        ("Errors", c["findings"].get("Error", 0)),
        ("Warnings", c["findings"].get("Warning", 0)),
        ("Notices", c["findings"].get("Notice", 0)),
        ("", ""),
        ("Datasets checked", ", ".join(result.datasets_checked) or "none (spec stage only)"),
        ("Catalogue rules run", c["rules"].get("ran", 0)),
        ("Skipped (inputs missing / class absent)", c["rules"].get("skipped", 0)),
        ("Need dataset values (give --data to run them)", c["rules"].get("data", 0)),
        ("Not compiled", c["rules"].get("unsupported", 0)),
    ]
    for r in rows:
        ws.append(r)
    for cell in ws["A"]:
        cell.font = Font(bold=True)
    ws.column_dimensions["A"].width = 46
    ws.column_dimensions["B"].width = 70
    ws.append(())
    ws.append(("Dataset", "Class", "Subclass", "Variables", "Errors", "Warnings", "Notices"))
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    per = Counter((f.dataset, f.severity) for f in result.findings)
    for ds in spec.datasets.values():
        ws.append((ds.name, ds.adam_class or ds.raw_class or "(none)", ds.subclass, len(ds.variables),
                   per[(ds.name, "Error")], per[(ds.name, "Warning")], per[(ds.name, "Notice")]))

    fs = wb.create_sheet("Findings")
    _sheet(fs, ["Severity", "Rule", "Regulators", "Dataset", "Variable", "Finding", "Rule text", "Cited", "Source", "Location"],
           [(f.severity, f.rule, f.regulators, f.dataset, f.variable, f.message, f.rule_text, f.cited, f.source, f.location)
            for f in result.findings],
           [10, 11, 20, 10, 12, 60, 50, 22, 26, 22])
    for row in fs.iter_rows(min_row=2):
        fill = _SEV_FILL.get(row[0].value)
        if fill:
            row[0].fill = PatternFill("solid", fgColor=fill)

    ns = wb.create_sheet("Non-standard Variables")
    _sheet(ns, ["Dataset", "Variable", "Label", "Type", "Origin", "What to check"],
           [(d, n, spec.datasets[d].variables[n].label, spec.datasets[d].variables[n].data_type,
             spec.datasets[d].variables[n].origin,
             "Not defined by the ADaM standard for this class: confirm no standard variable fits, and that the "
             "name follows ADaMIG naming conventions (suffixes FL/FN, DT/TM/DTM, GRy, N for numeric versions)")
            for d, names in result.nonstandard.items() for n in names],
           [10, 12, 40, 9, 12, 70])

    cs = wb.create_sheet("Rule Coverage")
    _sheet(cs, ["Rule", "IG", "Class", "Subclass", "Failure criterion", "Condition", "Outcome", "Why",
                "Datasets checked", "Findings", "Variables without listed values", "Interpretation"],
           [(c.rule.ref, c.rule.ig, ", ".join(c.rule.classes), ", ".join(c.rule.subclasses), c.rule.text,
             c.rule.condition, c.outcome, c.reason, c.datasets, c.findings, c.unverifiable, c.rule.note)
            for c in result.coverage],
           [11, 5, 14, 10, 50, 40, 11, 34, 9, 9, 12, 36])
    wb.save(path)


def write_json(result: Result, path: str) -> None:
    out = {
        "spec": result.spec.source, "ig": result.ig, "catalogue": result.catalogue,
        "summary": counts(result),
        "findings": [asdict(f) for f in result.findings],
        "coverage": [{"rule": c.rule.ref, "outcome": c.outcome, "reason": c.reason,
                      "datasets": c.datasets, "findings": c.findings} for c in result.coverage],
    }
    json.dump(out, open(path, "w"), indent=1)


def console(result: Result, limit: int = 25) -> str:
    c = counts(result)
    lines = [
        f"Spec: {result.spec.source}",
        f"ADaMIG {result.ig} (chosen)"
        + (f", spec declares {result.spec.ig_version}" if result.spec.ig_version and result.spec.ig_version != result.ig else "")
        + f" · {result.catalogue or 'built-in checks only'}"
        + f" · {result.ct or 'CT not checked'}"
        + ("" if result.spec.sdtm is not None else " · no SDTM metadata"),
        f"{c['findings'].get('Error', 0)} errors, {c['findings'].get('Warning', 0)} warnings, "
        f"{c['findings'].get('Notice', 0)} notices",
    ]
    if result.coverage:
        lines.append(f"Catalogue rules: {c['rules'].get('ran', 0)} ran, {c['rules'].get('skipped', 0)} skipped, "
                     f"{c['rules'].get('data', 0)} need data, {c['rules'].get('unsupported', 0)} not compiled")
    for f in result.findings[:limit]:
        where = ".".join(x for x in (f.dataset, f.variable) if x)
        reg = f" [{f.regulators}]" if f.regulators and f.regulators != "FDA" else ""
        lines.append(f"  {f.severity:<7} {f.rule:<9} {where:<18} {f.message}{reg}")
    if len(result.findings) > limit:
        lines.append(f"  ... {len(result.findings) - limit} more in the report")
    return "\n".join(lines)
