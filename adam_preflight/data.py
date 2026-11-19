"""Datasets: read XPT, SAS7BDAT, Dataset-JSON, CSV and Excel into one table shape.

Tables are column-oriented (name -> list of values); missing values are None
whatever the format (SAS '.', '._', '.A'-'.Z', blank characters, empty cells).
The SAS transport (XPT v5) reader is implemented here rather than borrowed: the
FDA and PMDA receive XPT, and a validator has to read its IBM floats, special
missing values and variable attributes exactly.
"""
from __future__ import annotations

import csv
import json
import math
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class VarMeta:
    name: str
    label: str = ""
    type: str = ""  # Num | Char
    length: int | None = None
    format: str = ""


@dataclass
class Table:
    name: str
    columns: dict[str, list] = field(default_factory=dict)
    meta: dict[str, VarMeta] = field(default_factory=dict)
    label: str = ""
    source: str = ""

    @property
    def nrows(self) -> int:
        return len(next(iter(self.columns.values()))) if self.columns else 0

    def has(self, name: str) -> bool:
        return name in self.columns

    def col(self, name: str) -> list:
        return self.columns[name]


def populated(v) -> bool:
    if v is None:
        return False
    if isinstance(v, str):
        return v.strip() != ""
    if isinstance(v, float):
        return not math.isnan(v)
    return True


# ---------------------------------------------------------------- XPT v5

def _ibm_to_float(b: bytes) -> float | None:
    b = b.ljust(8, b"\x00")
    if b[1:] == b"\x00" * 7 and (b[0] in (0x2E, 0x5F) or 0x41 <= b[0] <= 0x5A):
        return None  # SAS missing: . ._ .A-.Z
    if b == b"\x00" * 8:
        return 0.0
    hi, lo = struct.unpack(">II", b)
    sign = -1.0 if hi & 0x80000000 else 1.0
    exponent = ((hi >> 24) & 0x7F) - 64
    fraction = ((hi & 0x00FFFFFF) * 2.0 ** 32 + lo) / 2.0 ** 56
    value = sign * fraction * 16.0 ** exponent
    # Some writers store zero as an unnormalised fraction with exponent 0 (~5e-79);
    # SAS shows such values as 0, and nothing real is that small.
    return 0.0 if abs(value) < 1e-70 else value


def read_xpt(path: str) -> list[Table]:
    data = Path(path).read_bytes()
    if not data.startswith(b"HEADER RECORD*******LIBRARY HEADER RECORD!!!!!!!"):
        if data.startswith(b"HEADER RECORD*******LIBV8"):
            raise ValueError(f"{path}: SAS transport v8 is not accepted by FDA/PMDA; save as XPT v5")
        raise ValueError(f"{path}: not a SAS transport (XPT) file")
    tables = []
    pos = 80 * 3
    while pos < len(data):
        hdr = data[pos:pos + 80]
        if not hdr.startswith(b"HEADER RECORD*******MEMBER  HEADER RECORD"):
            break
        namestr_len = int(hdr[74:78])
        pos += 80 * 2  # member header + descriptor header
        member = data[pos:pos + 160]
        name = member[8:16].decode("latin-1").strip()
        label = member[80 + 32:80 + 72].decode("latin-1").strip()
        pos += 160
        nh = data[pos:pos + 80]
        if not nh.startswith(b"HEADER RECORD*******NAMESTR HEADER RECORD"):
            raise ValueError(f"{path}: malformed NAMESTR header")
        nvars = int(nh[54:58])
        pos += 80
        metas, layout = [], []
        for i in range(nvars):
            ns = data[pos + i * namestr_len: pos + (i + 1) * namestr_len]
            ntype, _, nlng, _ = struct.unpack(">hhhh", ns[0:8])
            vname = ns[8:16].decode("latin-1").strip()
            vlabel = ns[16:56].decode("latin-1").strip()
            fmt = ns[56:64].decode("latin-1").strip()
            fl, fd = struct.unpack(">hh", ns[64:68])
            npos = struct.unpack(">i", ns[84:88])[0]
            fmt_text = f"{fmt}{fl or ''}.{fd or ''}" if fmt else ""
            metas.append(VarMeta(vname, vlabel, "Num" if ntype == 1 else "Char", nlng, fmt_text))
            layout.append((vname, ntype, npos, nlng))
        pos += math.ceil(nvars * namestr_len / 80) * 80
        oh = data[pos:pos + 80]
        if not oh.startswith(b"HEADER RECORD*******OBS     HEADER RECORD"):
            raise ValueError(f"{path}: malformed OBS header")
        pos += 80
        end = data.find(b"HEADER RECORD*******MEMBER  HEADER RECORD", pos)
        body = data[pos:end if end != -1 else len(data)]
        rowlen = sum(l for *_, l in layout)
        nrows = len(body) // rowlen if rowlen else 0
        while nrows and body[(nrows - 1) * rowlen: nrows * rowlen].strip(b" ") == b"":
            nrows -= 1  # trailing blank padding of the last 80-byte record
        cols = {m.name: [] for m in metas}
        for r in range(nrows):
            row = body[r * rowlen:(r + 1) * rowlen]
            for vname, ntype, npos_, nlng in layout:
                raw = row[npos_:npos_ + nlng]
                if ntype == 1:
                    cols[vname].append(_ibm_to_float(raw))
                else:
                    s = raw.decode("latin-1").rstrip()
                    cols[vname].append(s if s else None)
        tables.append(Table(name=name.upper(), columns=cols, meta={m.name: m for m in metas}, label=label, source=path))
        pos = end if end != -1 else len(data)
    return tables


# ---------------------------------------------------------------- other formats

def read_dataset_json(path: str) -> Table:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if "columns" in doc and "rows" in doc:  # Dataset-JSON v1.1
        cols_meta, rows, name, label = doc["columns"], doc["rows"], doc.get("name", ""), doc.get("label", "")
    else:  # v1.0: clinicalData / referenceData -> itemGroupData -> {oid: {...}}
        block = doc.get("clinicalData") or doc.get("referenceData") or {}
        ig = next(iter(block.get("itemGroupData", {}).values()))
        cols_meta = ig["items"][1:]  # first item is ITEMGROUPDATASEQ
        rows = [r[1:] for r in ig["itemData"]]
        name, label = ig.get("name", ""), ig.get("label", "")
    t = Table(name=(name or Path(path).stem).upper(), label=label, source=path)
    for i, c in enumerate(cols_meta):
        n = c["name"].upper()
        num = c.get("dataType", c.get("type", "")) in ("integer", "float", "double", "decimal")
        t.meta[n] = VarMeta(n, c.get("label", ""), "Num" if num else "Char", c.get("length"), c.get("displayFormat", ""))
        t.columns[n] = [_clean(r[i] if i < len(r) else None, num) for r in rows]
    return t


def _clean(v, numeric: bool):
    if v is None or (isinstance(v, str) and v.strip() == ""):
        return None
    if numeric:
        try:
            return float(v)
        except (TypeError, ValueError):
            return None
    return str(v).rstrip()


def _typed_columns(name: str, headers: list[str], rows: list[list], source: str) -> Table:
    t = Table(name=name.upper(), source=source)
    for i, h in enumerate(headers):
        n = str(h).strip().upper()
        vals = [r[i] if i < len(r) else None for r in rows]
        nonblank = [v for v in vals if v is not None and str(v).strip() != ""]
        numeric = bool(nonblank) and all(_is_number(v) for v in nonblank)
        t.columns[n] = [_clean(v, numeric) for v in vals]
        t.meta[n] = VarMeta(n, "", "Num" if numeric else "Char",
                            None if numeric else max((len(str(v)) for v in nonblank), default=None))
    return t


def _is_number(v) -> bool:
    if isinstance(v, (int, float)):
        return True
    return bool(re.fullmatch(r"\s*[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?\s*", str(v)))


def read_csv_table(path: str) -> Table:
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    return _typed_columns(Path(path).stem, rows[0], rows[1:], path) if rows else Table(Path(path).stem.upper(), source=path)


def read_excel_table(path: str) -> list[Table]:
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        rows = [r for r in rows if any(c is not None and str(c).strip() for c in r)]
        if rows:
            out.append(_typed_columns(ws.title, rows[0], rows[1:], f"{path}!{ws.title}"))
    return out


def read_sas7bdat(path: str) -> Table:
    try:
        import pandas as pd
    except ImportError as e:  # optional: pip install adam-preflight[data]
        raise ImportError("reading .sas7bdat needs pandas: pip install 'adam-preflight[data]'") from e
    reader = pd.read_sas(path, format="sas7bdat", encoding="latin-1", iterator=True)
    df = reader.read()
    t = Table(name=Path(path).stem.upper(), source=path, label=getattr(reader, "file_label", "") or "")
    for c in reader.columns:
        n = (c.name.decode() if isinstance(c.name, bytes) else c.name).upper()
        lab = c.label.decode("latin-1") if isinstance(c.label, bytes) else (c.label or "")
        fmt = c.format.decode() if isinstance(c.format, bytes) else (c.format or "")
        num = (c.ctype in (b"d", "d"))
        t.meta[n] = VarMeta(n, lab, "Num" if num else "Char", c.length, fmt)
        col = df[c.name if c.name in df.columns else n]
        t.columns[n] = [_clean(None if (isinstance(v, float) and math.isnan(v)) else v, num) for v in col.tolist()]
    return t


def read_data(paths: list[str]) -> dict[str, Table]:
    """Read datasets from files and folders; one table per dataset name."""
    out: dict[str, Table] = {}
    files: list[Path] = []
    for p in paths:
        q = Path(p)
        files += sorted(f for f in q.iterdir() if f.is_file()) if q.is_dir() else [q]
    for f in files:
        ext = f.suffix.lower()
        tables: list[Table] = []
        if ext == ".xpt":
            tables = read_xpt(str(f))
        elif ext == ".sas7bdat":
            tables = [read_sas7bdat(str(f))]
        elif ext in (".json", ".ndjson") and f.stem.lower() != "define":
            tables = [read_dataset_json(str(f))]
        elif ext == ".csv":
            tables = [read_csv_table(str(f))]
        elif ext in (".xlsx", ".xlsm"):
            tables = read_excel_table(str(f))
        for t in tables:
            if not t.name:
                t.name = f.stem.upper()
            out[t.name] = t
    return out
