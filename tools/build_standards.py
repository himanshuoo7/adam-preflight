"""Build adam_preflight/data/adam_standards.json from CDISC CORE's metadata cache.

CDISC CORE (github.com/cdisc-org/cdisc-rules-engine, MIT) ships the CDISC Library
metadata for every ADaM standard as Python pickles. This script loads them with an
unpickler that refuses every class (the files hold only plain data) and keeps what
spec validation needs: for each standard and data structure, each variable's label,
type, core status, IG value list and CDISC codelist codes.

    python tools/build_standards.py <folder with standards_details.pkl>
"""
from __future__ import annotations

import json
import pickle
import pickletools
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "adam_preflight" / "data" / "adam_standards.json"
STANDARDS = ["adamig-1-0", "adamig-1-1", "adamig-1-2", "adamig-1-3", "adam-occds-1-0", "adam-occds-1-1",
             "adam-adae-1-0", "adam-tte-1-0", "adam-md-1-0", "adam-nca-1-0", "adam-poppk-1-0"]


class _DataOnly(pickle.Unpickler):
    def find_class(self, module, name):
        raise pickle.UnpicklingError(f"refusing to load {module}.{name}: data-only pickle expected")


def load(path: Path):
    data = path.read_bytes()
    bad = {op.name for op, _, _ in pickletools.genops(data)} & {
        "GLOBAL", "STACK_GLOBAL", "REDUCE", "INST", "OBJ", "NEWOBJ", "NEWOBJ_EX", "BUILD"}
    if bad:
        raise SystemExit(f"{path}: contains {sorted(bad)}; not a data-only pickle")
    return _DataOnly(open(path, "rb")).load()


def codelists(var: dict) -> list[str]:
    links = (var.get("_links") or {}).get("codelist") or []
    if isinstance(links, dict):
        links = [links]
    return sorted({l["href"].rstrip("/").split("/")[-1] for l in links if l.get("href")})


def main(folder: str) -> None:
    details = load(Path(folder) / "standards_details.pkl")
    out = {"source": "CDISC Library metadata via CDISC CORE resources/cache (MIT)", "standards": {}}
    for std in STANDARDS:
        d = details.get(f"standards/adam/{std}")
        if not d:
            print(f"missing {std}", file=sys.stderr)
            continue
        structs = {}
        for ds in d.get("dataStructures", []):
            vars_ = {}
            for vs in ds.get("analysisVariableSets", []) or []:
                for v in vs.get("analysisVariables", []) or []:
                    vars_[v["name"]] = {
                        "label": v.get("label", ""),
                        "type": v.get("simpleDatatype", ""),
                        "core": v.get("core", ""),
                        "codelists": codelists(v),
                        "values": v.get("valueList") or [],
                        "set": vs.get("label") or vs.get("name", ""),
                    }
            structs[ds["name"]] = {"label": ds.get("label", ""), "class": ds.get("class", ""),
                                   "subclass": ds.get("subClass", ""), "variables": vars_}
        out["standards"][std] = {"version": d.get("version"), "date": d.get("effectiveDate"),
                                 "label": d.get("label"), "structures": structs}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, separators=(",", ":"), sort_keys=True))
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB)")

    # Variable -> CDISC codelist codes for the SDTMIG and ADaM standards (SDTM variables
    # are often copied into ADaM: AESEV keeps the SDTM severity codelist).
    maps = load(Path(folder) / "variable_codelist_maps.pkl")
    keep = {k.removesuffix("-codelists"): {v: c for v, c in m.items() if v != "name"}
            for k, m in maps.items() if k.startswith(("sdtmig-", "adam-"))}
    cm = OUT.with_name("codelist_maps.json")
    cm.write_text(json.dumps(keep, separators=(",", ":"), sort_keys=True))
    print(f"wrote {cm} ({cm.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main(sys.argv[1])
