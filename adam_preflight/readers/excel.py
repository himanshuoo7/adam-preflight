"""Read an ADaM spec workbook (Pinnacle 21 template or a sponsor template).

Sheets are recognised by their header row, not their names, and columns by a list of
aliases, so most templates load without configuration. A template that still does
not load can be described with a small JSON mapping (see --template).
"""
from __future__ import annotations

import json
import re

import openpyxl

from ..ig import infer_subclass, norm_class, norm_ig_version, norm_subclass
from ..model import Codelist, Dataset, Spec, ValueLevel, Variable, WhereCondition

# role -> field -> header aliases (lower-case, first match wins)
ALIASES: dict[str, dict[str, list[str]]] = {
    "datasets": {
        "name": ["dataset", "dataset name", "domain name", "domain"],
        "label": ["label", "dataset label", "description"],
        "class": ["class", "dataset class"],
        "subclass": ["subclass", "sub class", "sub-class"],
        "structure": ["structure", "data structure"],
        "keys": ["key variables", "keys", "key"],
        "comment": ["comment", "documentation", "comments", "description"],
    },
    "variables": {
        "dataset": ["dataset", "domain name", "dataset name", "domain"],
        "name": ["variable", "variable name", "name"],
        "label": ["label", "variable label"],
        "type": ["data type", "type"],
        "length": ["length", "max length"],
        "format": ["format", "display format"],
        "codelist": ["codelist", "controlled terms", "controlled term", "codelist id",
                     "controlled term or format", "controlled terms or format"],
        "origin": ["origin"],
        "predecessor": ["predecessor", "source variable"],
        "method": ["method", "computational method", "derivation", "method id", "algorithm"],
        "comment": ["comment", "definition / comments", "comments", "definition"],
        "mandatory": ["mandatory"],
        "order": ["order", "variable order"],
    },
    "valuelevel": {
        "dataset": ["dataset", "domain name", "dataset name"],
        "variable": ["variable", "variable name"],
        "where": ["where clause", "where", "where clause id"],
        "type": ["data type", "type"],
        "length": ["length", "max length"],
        "format": ["format", "display format"],
        "codelist": ["codelist", "controlled term", "controlled terms"],
        "origin": ["origin"],
        "method": ["method", "computational method", "derivation"],
        "comment": ["comment", "definition/comments", "definition / comments"],
    },
    "whereclauses": {
        "id": ["id"], "dataset": ["dataset"], "variable": ["variable"],
        "comparator": ["comparator"], "value": ["value"],
    },
    "codelists": {
        "id": ["id", "codelist id", "codelist name", "codelist"],
        "name": ["name", "codelist name"],
        "type": ["data type"],
        "term": ["term", "coded value", "value", "submission value"],
        "decode": ["decoded value", "description / decoded value", "decode"],
        "nci_code": ["nci codelist code", "codelist code", "nci code"],
        "term_code": ["nci term code", "term code"],
    },
    "methods": {
        "id": ["id", "computational method name", "method name", "method"],
        "description": ["description", "definition / comments", "definition"],
    },
    "comments": {"id": ["id"], "description": ["description"]},
    "dictionaries": {"id": ["id"], "dictionary": ["dictionary"]},
    "study": {"attribute": ["attribute"], "value": ["value"]},
}

# Headers that must be present for a sheet to take a role (checked in this order).
SIGNATURES = [
    ("whereclauses", {"comparator"}),
    ("valuelevel", {"where clause"}),
    ("study", {"attribute", "value"}),
    ("dictionaries", {"dictionary"}),
    ("codelists", {"term"}), ("codelists", {"coded value"}),
    ("variables", {"label"}),  # + a variable-name column, checked below
    ("methods", {"computational method name"}), ("methods", {"expression context"}),
    ("comments", {"id", "description"}),
    ("datasets", {"structure"}), ("datasets", {"data structure"}), ("datasets", {"key variables"}),
]

_FORMAT_RE = re.compile(r"^\$?[A-Z][A-Z0-9_]*\d*\.\d*$", re.I)


def _s(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _int(v) -> int | None:
    s = _s(v)
    return int(float(s)) if re.fullmatch(r"\d+(\.0+)?", s) else None


def _role(headers: set[str], sheet_name: str) -> str | None:
    for role, required in SIGNATURES:
        if required <= headers:
            if role == "variables" and not headers & {"variable", "variable name"}:
                continue
            if role == "datasets" and headers & {"variable", "variable name"}:
                continue
            return role
    return None


def _columns(headers: list[str], role: str, overrides: dict | None) -> dict[str, int]:
    """field -> column index. Overrides (from a template mapping) win."""
    lower = [h.lower() for h in headers]
    cols: dict[str, int] = {}
    used: set[int] = set()
    fields = dict(ALIASES[role])
    for fld, aliases in fields.items():
        if overrides and fld in overrides:
            aliases = [overrides[fld].lower()] + aliases
        for a in aliases:
            if a in lower and lower.index(a) not in used:
                cols[fld] = lower.index(a)
                used.add(cols[fld])
                break
    return cols


def _rows(ws):
    """(sheet row number, header list, data rows) skipping leading blank rows."""
    it = ws.iter_rows(values_only=True)
    for n, row in enumerate(it, start=1):
        if row and any(c is not None and _s(c) for c in row):
            headers = [_s(c) for c in row]
            data = []
            for m, r in enumerate(it, start=n + 1):
                if r and any(c is not None and _s(c) for c in r):
                    data.append((m, r))
            return headers, data
    return [], []


def _norm_type(raw: str, name: str) -> str:
    """Sponsor templates write 'Date' for SAS numeric dates (ADT) and for ISO text
    dates (ASTDTC). Define-XML keeps 'date'/'datetime'/'time' for ISO text only, so
    numeric date/time variables are mapped to 'integer' to match define.xml."""
    t = raw.strip().lower()
    t = {"char": "text", "character": "text", "string": "text", "num": "integer",
         "numeric": "integer"}.get(t, t)
    if t in ("date", "datetime", "time") and not name.upper().endswith("DTC"):
        return "integer"
    return t


def read_excel(path: str, template: str | None = None) -> Spec:
    mapping = json.load(open(template)) if template else {}
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    spec = Spec(source=path)
    by_role: dict[str, tuple] = {}
    for ws in wb.worksheets:
        headers, data = _rows(ws)
        role = (mapping.get("sheets", {}).get(ws.title)
                or _role({h.lower() for h in headers if h}, ws.title))
        if role and role not in by_role:
            by_role[role] = (ws.title, headers, data)
    if "variables" not in by_role:
        raise ValueError(f"{path}: no sheet looks like a variables sheet "
                         "(needs Variable/Variable Name and Label columns)")

    def table(role):
        if role not in by_role:
            return []
        title, headers, data = by_role[role]
        cols = _columns(headers, role, mapping.get("columns", {}).get(role))
        out = []
        for rownum, r in data:
            rec = {f: _s(r[i]) if i < len(r) else "" for f, i in cols.items()}
            rec["_row"] = f"{title}!{rownum}"
            out.append(rec)
        return out

    for rec in table("study"):
        attr = rec.get("attribute", "").lower()
        if attr in ("standardversion", "standard version", "adamig version"):
            spec.ig_version = norm_ig_version(rec.get("value"))
        m = re.match(r"^(sdtm|adam|define-xml|define) ?ct ?(version)?$", attr)
        if m and rec.get("value"):
            spec.ct_versions[m.group(1).upper().replace("DEFINE", "DEFINE-XML").replace("DEFINE-XML-XML", "DEFINE-XML")] = rec["value"]

    # Codelists (one row per term)
    for rec in table("codelists"):
        cid = rec.get("id") or rec.get("name")
        if not cid:
            continue
        cl = spec.codelists.setdefault(cid, Codelist(id=cid, name=rec.get("name", ""), data_type=rec.get("type", ""),
                                                     row=rec["_row"]))
        cl.nci_code = cl.nci_code or rec.get("nci_code", "")
        term = rec.get("term", "")
        if term and term not in cl.terms:
            cl.terms.append(term)
            if rec.get("decode"):
                cl.decodes[term] = rec["decode"]
            if rec.get("term_code"):
                cl.term_codes[term] = rec["term_code"]
    for rec in table("dictionaries"):
        if rec.get("id"):
            spec.codelists[rec["id"]] = Codelist(id=rec["id"], external=rec.get("dictionary") or "external")

    methods = {r["id"]: r.get("description", "") for r in table("methods") if r.get("id")}
    spec.methods = methods
    comments = {r["id"]: r.get("description", "") for r in table("comments") if r.get("id")}

    for rec in table("datasets"):
        name = rec.get("name", "").upper()
        if not name:
            continue
        comment = rec.get("comment", "")
        spec.datasets[name] = Dataset(
            name=name, label=rec.get("label", ""), raw_class=rec.get("class", ""),
            adam_class=norm_class(rec.get("class", "")),
            subclass=norm_subclass(rec.get("subclass", "")),
            structure=rec.get("structure", ""),
            keys=[k.strip().upper() for k in re.split(r"[,\s]+", rec.get("keys", "")) if k.strip()],
            comment=comments.get(comment, comment), row=rec["_row"],
        )

    for rec in table("variables"):
        dsname, vname = rec.get("dataset", "").upper(), rec.get("name", "").upper()
        if not dsname or not vname:
            continue
        ds = spec.datasets.get(dsname)
        if ds is None:
            ds = spec.datasets[dsname] = Dataset(name=dsname, row="(not on the datasets sheet)")
            spec.warnings.append(f"{dsname}: variables are listed but the dataset is not on the datasets sheet")
        ref = rec.get("codelist", "")
        codelist, fmt = ref, rec.get("format", "")
        if ref and ref not in spec.codelists and _FORMAT_RE.match(ref):
            codelist, fmt = "", fmt or ref  # a combined "codelist or format" column holding a format
        elif ref and ref not in spec.codelists and _is_dictionary(ref):
            spec.codelists[ref] = Codelist(id=ref, external=ref.strip("[] ").upper())
        origin = rec.get("origin", "")
        comment = comments.get(rec.get("comment", ""), rec.get("comment", ""))
        predecessor = rec.get("predecessor", "")
        if origin.lower() == "predecessor" and not predecessor and "predecessor" not in _present(by_role, "variables"):
            predecessor, comment = comment, ""  # templates that put the source in the comment column
        mref = rec.get("method", "")
        var = Variable(
            dataset=dsname, name=vname, label=rec.get("label", ""),
            data_type=_norm_type(rec.get("type", ""), vname), length=_int(rec.get("length")),
            format=fmt, codelist=codelist, origin=origin, predecessor=predecessor,
            method=methods.get(mref, mref), method_id=mref if mref in methods else "",
            comment=comment, mandatory=rec.get("mandatory", ""), order=_int(rec.get("order")),
            row=rec["_row"],
        )
        if vname in ds.variables:
            spec.warnings.append(f"{dsname}.{vname} is listed twice ({ds.variables[vname].row} and {var.row})")
        ds.variables[vname] = var

    for ds in spec.datasets.values():
        if not ds.subclass:
            ds.subclass = infer_subclass(ds.name, ds.adam_class, set(ds.variables))

    wheres: dict[str, list[WhereCondition]] = {}
    for rec in table("whereclauses"):
        wheres.setdefault(rec.get("id", ""), []).append(WhereCondition(
            variable=rec.get("variable", "").upper(), comparator=rec.get("comparator", "EQ").upper(),
            values=[v.strip() for v in rec.get("value", "").split(",") if v.strip()]))
    for rec in table("valuelevel"):
        wid = rec.get("where", "")
        conds = wheres.get(wid, _parse_where(wid))
        readable = " and ".join(f"{c.variable} {c.comparator} {','.join(c.values)}" for c in conds) or wid
        spec.value_level.append(ValueLevel(
            dataset=rec.get("dataset", "").upper(), variable=rec.get("variable", "").upper(),
            where=conds, where_text=readable,
            data_type=_norm_type(rec.get("type", ""), rec.get("variable", "")),
            length=_int(rec.get("length")), format=rec.get("format", ""),
            codelist=rec.get("codelist", ""), origin=rec.get("origin", ""),
            method=methods.get(rec.get("method", ""), rec.get("method", "")),
            comment=comments.get(rec.get("comment", ""), rec.get("comment", "")), row=rec["_row"],
        ))
    return spec


_DICTIONARIES = {"MEDDRA", "WHODRUG", "WHODD", "WHO-DD", "WHO DRUG", "LOINC", "SNOMED", "UNII", "ISO 3166",
                 "ISO3166", "ISO 8601", "ISO8601", "MED-RT", "NDF-RT", "ATC", "CTCAE", "UCUM"}


def _is_dictionary(ref: str) -> bool:
    """'[MEDDRA]', 'MedDRA', 'WHODrug' name an external dictionary, not a codelist."""
    t = ref.strip()
    return (t.startswith("[") and t.endswith("]")) or t.upper() in _DICTIONARIES


def _present(by_role, role) -> set[str]:
    if role not in by_role:
        return set()
    _, headers, _ = by_role[role]
    cols = _columns(headers, role, None)
    return set(cols)


def _parse_where(text: str) -> list[WhereCondition]:
    """Inline where clauses like 'PARAMCD EQ ACITM01' or 'ADADAS.PARAMCD.EQ.ACITM01'."""
    out = []
    for part in re.split(r"\s+and\s+", text or "", flags=re.I):
        m = re.match(r"^(?:\w+\.)?(\w+)[ .](EQ|NE|IN|NOTIN|LT|LE|GT|GE)[ .](.+)$", part.strip(), re.I)
        if m:
            out.append(WhereCondition(m.group(1).upper(), m.group(2).upper(),
                                      [v.strip() for v in m.group(3).split(",")]))
    return out
