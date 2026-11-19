"""Where the tool finds the files users download themselves (CDISC and PMDA rule
workbooks, Define-XML schemas), remembered in ~/.adam-preflight/config.json."""
from __future__ import annotations

import json
import os
from pathlib import Path


def home() -> Path:
    return Path(os.environ.get("ADAM_PREFLIGHT_HOME", Path.home() / ".adam-preflight"))


def load() -> dict:
    p = home() / "config.json"
    return json.loads(p.read_text()) if p.exists() else {}


def save(update: dict) -> None:
    cfg = load()
    cfg.update(update)
    home().mkdir(parents=True, exist_ok=True)
    (home() / "config.json").write_text(json.dumps(cfg, indent=1))


def scan(folder: str) -> dict:
    """Recognise each workbook by its sheets, not its file name."""
    import openpyxl
    from .definechecks import find_schemas
    found: dict = {}
    for root, _, files in os.walk(folder):
        for f in sorted(files):
            if not f.lower().endswith(".xlsx") or f.startswith("~$"):
                continue
            p = os.path.join(root, f)
            try:
                sheets = set(openpyxl.load_workbook(p, read_only=True).sheetnames)
            except Exception:
                continue
            if "Rules Catalogue" in sheets:
                found["adam_rules"] = max(found.get("adam_rules", ""), p)  # latest-named catalogue
            elif "DefineRules" in sheets:
                found["define_rules"] = p
            elif {"ADaM Rules", "Define-XML Rules"} <= sheets:
                found["pmda_rules"] = max(found.get("pmda_rules", ""), p)
    schemas = find_schemas(folder)
    if schemas:
        found["define_schemas"] = schemas
    return found
