"""The dataset stage: run the catalogue's data rules on the datasets, check values
against the spec's codelists, and check that the datasets match their spec.

Without a spec, the datasets' own metadata (labels, types, lengths, formats) becomes
the spec, so every spec-stage check also runs on finished datasets.
"""
from __future__ import annotations

import re

from . import datarules
from .catalogue import Rule
from .data import Table, populated
from .engine import Coverage, Finding, Result, applies
from .ig import infer_subclass, norm_class
from .model import Dataset, Spec, Variable


def spec_from_tables(tables: dict[str, Table], source: str) -> Spec:
    spec = Spec(source=source)
    for t in tables.values():
        cls = _infer_class(t)
        ds = Dataset(name=t.name, label=t.label, adam_class=cls, raw_class=cls, row=f"{t.name} (dataset)")
        for n, m in t.meta.items():
            ds.variables[n] = Variable(dataset=t.name, name=n, label=m.label,
                                       data_type="float" if m.type == "Num" else "text", length=m.length,
                                       format=m.format, row=f"{t.name}.{n}")
        ds.subclass = infer_subclass(t.name, cls, set(t.columns))
        spec.datasets[t.name] = ds
    return spec


def _infer_class(t: Table) -> str:
    if t.name == "ADSL":
        return "ADSL"
    if t.has("PARAMCD") and (t.has("AVAL") or t.has("AVALC")):
        return "BDS"
    if any(t.has(v) for v in ("AETERM", "AEDECOD", "CMDECOD", "MHDECOD", "CMTRT")) or any(c.endswith("DECOD") for c in t.columns):
        return "OCCDS"
    return "OTHER"


def _dataset_for(spec: Spec, t: Table) -> Dataset:
    ds = spec.datasets.get(t.name)
    if ds is None:
        cls = _infer_class(t)
        ds = Dataset(name=t.name, adam_class=cls, raw_class=cls)
    if not ds.subclass:
        ds.subclass = infer_subclass(t.name, ds.adam_class, set(t.columns))
    return ds


def run_data_rules(spec: Spec, tables: dict[str, Table], rules: list[Rule], result: Result,
                   sdtm: dict[str, Table] | None) -> None:
    for rule in (r for r in rules if r.ig == result.ig and r.status == "data"):
        cov = Coverage(rule, "ran")
        result.coverage.append(cov)
        if not rule.kind:
            cov.outcome, cov.reason = "unsupported", "data rule phrasing not compiled"
            continue
        if rule.kind in ("d_join_equal", "d_in_dm", "d_seq_trace", "d_sdtm_copy", "d_present_if_sdtm") and not sdtm:
            cov.outcome, cov.reason = "skipped", "needs the SDTM datasets (--sdtm-data)"
            continue
        if rule.kind in ("d_one_value",) and rule.params.get("scope") == "study":
            combined = _combine(tables, [rule.params["a"], rule.params["b"]])
            targets = [combined] if combined else []
        else:
            targets = [t for t in tables.values() if applies(rule, _dataset_for(spec, t))]
        for t in targets:
            cov.datasets += 1
            for var, rows, examples in datarules.run(rule, rule.kind, rule.params, t, tables, sdtm):
                cov.findings += 1
                n = len(rows)
                result.findings.append(Finding(
                    rule=rule.ref, source=result.catalogue or "CDISC ADaM Conformance Rules", severity="Error",
                    dataset=t.name, variable=var,
                    message=(f"{n} record{'s' if n != 1 else ''}: " if n else "") + "; ".join(str(e) for e in examples),
                    rule_text=rule.text + (f" (when: {rule.condition})" if rule.condition else ""),
                    cited=rule.cited, location="data", topic="data"))
        if cov.datasets == 0:
            cov.outcome, cov.reason = "skipped", "no dataset of this class in the data"


def _combine(tables: dict[str, Table], names: list[str]):
    """'Within a study' rules: stack every dataset that has the variables."""
    from .patterns import has_placeholder
    if any(has_placeholder(n) for n in names if n):
        return None
    cols = [n for n in names if n]
    have = [t for t in tables.values() if all(t.has(c) for c in cols)]
    if len(have) < 1:
        return None
    out = Table(name="(study)", columns={c: [] for c in cols + ["USUBJID"]})
    for t in have:
        for c in cols:
            out.columns[c] += t.col(c)
        out.columns["USUBJID"] += t.col("USUBJID") if t.has("USUBJID") else [None] * t.nrows
    return out


# ---------------------------------------------------------------- values vs spec

def _where_rows(t: Table, where) -> list[bool]:
    keep = [True] * t.nrows
    for w in where:
        if not t.has(w.variable):
            return [False] * t.nrows
        col = t.col(w.variable)
        vals = set(w.values)
        for i in range(t.nrows):
            v = col[i]
            s = (str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)) if v is not None else ""
            ok = (s in vals) if w.comparator in ("EQ", "IN") else (s not in vals) if w.comparator in ("NE", "NOTIN") else True
            keep[i] = keep[i] and ok
    return keep


def run_value_checks(spec: Spec, tables: dict[str, Table], rules: list[Rule] | None, result: Result) -> None:
    """Data values against the spec's codelists, and the catalogue's value rules
    (SAFFL is Y or N; ABLFL never N...) against the actual values."""
    out = result.findings
    for t in tables.values():
        ds = spec.datasets.get(t.name)
        if ds is None:
            continue
        for n, v in ds.variables.items():
            if not t.has(n):
                continue
            col = t.col(n)
            cl = spec.codelists.get(v.codelist) if v.codelist else None
            vlm = spec.value_level_for(t.name, n)
            checks = []
            if cl is not None and cl.enumerated:
                checks.append((cl, [True] * t.nrows, ""))
            for vl in vlm:
                vcl = spec.codelists.get(vl.codelist) if vl.codelist else None
                if vcl is not None and vcl.enumerated:
                    checks.append((vcl, _where_rows(t, vl.where), f" where {vl.where_text}"))
            for c, mask, where in checks:
                allowed = set(c.terms)
                bad = sorted({_s(col[i]) for i in range(t.nrows) if mask[i] and populated(col[i]) and _s(col[i]) not in allowed})
                if bad:
                    out.append(Finding(rule="SPC-V01", source="Built-in", severity="Error", dataset=t.name, variable=n,
                                       message=f"values not in codelist {c.id}{where}: {', '.join(bad[:8])}" + (" ..." if len(bad) > 8 else ""),
                                       location="data", topic="values"))
    if not rules:
        return
    from .patterns import matches
    for rule in (r for r in rules if r.ig == result.ig and r.kind in ("allowed_values", "forbidden_value")):
        for t in tables.values():
            if not applies(rule, _dataset_for(spec, t)):
                continue
            for n, _ in matches(rule.params["pat"], t.columns):
                col = t.col(n)
                if rule.kind == "allowed_values":
                    allowed = set(rule.params["values"])
                    bad = [i for i in range(t.nrows) if (populated(col[i]) and _s(col[i]) not in allowed)
                           or (not populated(col[i]) and not rule.params["null_ok"])]
                    what = " or ".join(rule.params["values"] + (["null"] if rule.params["null_ok"] else []))
                else:
                    bad = [i for i in range(t.nrows) if _s(col[i]) in set(rule.params["values"])]
                    what = "never " + " or ".join(rule.params["values"])
                if bad:
                    vals = sorted({_s(col[i]) if populated(col[i]) else "(null)" for i in bad})
                    out.append(Finding(rule=rule.ref, source=result.catalogue, severity="Error", dataset=t.name, variable=n,
                                       message=f"{len(bad)} record{'s' if len(bad) != 1 else ''} with {', '.join(vals[:6])}; {n} must be {what}",
                                       rule_text=rule.text, cited=rule.cited, location="data", topic="data-values"))


def _s(v) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return "" if v is None else str(v)


# ---------------------------------------------------------------- spec vs data

def run_consistency(spec: Spec, tables: dict[str, Table], result: Result) -> None:
    out = result.findings
    for name in sorted(set(spec.datasets) - set(tables)):
        if spec.datasets[name].variables:
            out.append(Finding(rule="SPC-X01", source="Built-in", severity="Warning", dataset=name, variable="",
                               message="in the spec but no dataset was given", location="data"))
    for name, t in tables.items():
        ds = spec.datasets.get(name)
        if ds is None:
            out.append(Finding(rule="SPC-X01", source="Built-in", severity="Error", dataset=name, variable="",
                               message="dataset is not in the spec", location="data"))
            continue
        for n in sorted(set(t.columns) - set(ds.variables)):
            out.append(Finding(rule="SPC-X02", source="Built-in", severity="Error", dataset=name, variable=n,
                               message="variable is in the dataset but not in the spec", location="data"))
        for n in sorted(set(ds.variables) - set(t.columns)):
            out.append(Finding(rule="SPC-X02", source="Built-in", severity="Error", dataset=name, variable=n,
                               message="variable is in the spec but not in the dataset", location="data"))
        for n, v in ds.variables.items():
            m = t.meta.get(n)
            if m is None:
                continue
            if v.data_type and (m.type == "Num") != v.is_numeric:
                out.append(Finding(rule="SPC-X03", source="Built-in", severity="Error", dataset=name, variable=n,
                                   message=f"spec type {v.data_type}, dataset type {m.type}", location="data"))
            if v.is_character and v.length and t.has(n):
                longest = max((len(str(x)) for x in t.col(n) if populated(x)), default=0)
                if longest > v.length:
                    out.append(Finding(rule="SPC-X04", source="Built-in", severity="Error", dataset=name, variable=n,
                                       message=f"values up to {longest} characters, spec length {v.length}", location="data"))
            if m.label and v.label and m.label.strip() != v.label.strip():
                out.append(Finding(rule="SPC-X05", source="Built-in", severity="Warning", dataset=name, variable=n,
                                   message=f'dataset label "{m.label}" vs spec "{v.label}"', location="data"))
        if ds.keys and all(t.has(k) for k in ds.keys):
            seen, dup = set(), 0
            for row in zip(*(t.col(k) for k in ds.keys)):
                dup += row in seen
                seen.add(row)
            if dup:
                out.append(Finding(rule="SPC-X06", source="Built-in", severity="Error", dataset=name, variable="",
                                   message=f"key variables {', '.join(ds.keys)} do not identify records uniquely ({dup} duplicates)",
                                   location="data"))
