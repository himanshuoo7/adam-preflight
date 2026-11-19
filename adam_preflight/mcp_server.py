"""ADaM Preflight as an MCP server (stdio).

Runs on the user's machine, next to their files, so specs and datasets never leave
it: an assistant (Claude Desktop, Claude Code, any MCP client) calls the tools with
file paths. Versions are parameters the caller must give; nothing is assumed.

    adam-preflight mcp          # started by the MCP client, speaks MCP on stdin/stdout
"""
from __future__ import annotations

from collections import Counter
from functools import lru_cache
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from . import __version__, config
from .api import available_versions, catalogue_label, read_spec, validate as run_validate
from .catalogue import load_catalogue

server = MCPServer(
    name="adam-preflight",
    title="ADaM Preflight",
    version=__version__,
    website_url="https://vajrra.ai/preflight.html",
    instructions=(
        "Validates CDISC ADaM specifications (Excel or define.xml) and ADaM datasets (XPT, SAS7BDAT, "
        "Dataset-JSON, CSV) against the CDISC ADaM Conformance Rules, the ADaM standards' metadata, CDISC "
        "Controlled Terminology, the Define-XML conformance rules and PMDA/FDA validation expectations. "
        "Always ask the user which ADaMIG version (1.0-1.3) and CT release apply; never guess them. "
        "Call setup_status first to see which rule sources are available."),
)


@lru_cache(maxsize=4)
def _rules(path: str):
    return load_catalogue(path)


def _pmda(path: str | None):
    if not path:
        return None
    from .regulators import Pmda
    return Pmda(path)


@server.tool(description="Which rule sources, ADaMIG versions and CT releases are available on this machine.")
def setup_status() -> dict:
    cfg = config.load()
    from .ct import cached_versions
    rules = cfg.get("adam_rules")
    return {
        "adam_conformance_rules": rules or "not set up: run `adam-preflight setup <folder>`",
        "adamig_versions": available_versions(_rules(rules) if rules else None),
        "ct_releases_downloaded": cached_versions(),
        "pmda_rules": cfg.get("pmda_rules") or "not set up",
        "define_xml_schemas": sorted(cfg.get("define_schemas", {})) or "not set up",
    }


@server.tool(description=(
    "Validate an ADaM spec (.xlsx), define.xml, or a folder of ADaM datasets. ig (ADaMIG version, e.g. '1.3') is "
    "required; ask the user. ct is a CDISC CT release date (YYYY-MM-DD) already downloaded, or omit to skip "
    "terminology checks. data / sdtm_data are dataset files or folders. Returns a summary and the most important "
    "findings; report_path writes the full Excel or JSON report."))
def validate(path: str, ig: str, ct: str | None = None, data: list[str] | None = None,
             sdtm_data: list[str] | None = None, sdtm_define: str | None = None,
             report_path: str | None = None, max_findings: int = 60) -> dict:
    from .data import read_data
    from .datacheck import spec_from_tables
    from .readers.define_xml import read_sdtm_metadata
    cfg = config.load()
    p = Path(path).expanduser()
    tables = read_data([str(Path(d).expanduser()) for d in data]) if data else None
    if p.is_dir():
        tables = read_data([str(p)])
        define = next((f for f in p.iterdir() if f.name.lower() == "define.xml"), None)
        spec = read_spec(str(define)) if define else spec_from_tables(tables, f"{p} (datasets)")
    else:
        spec = read_spec(str(p))
    if sdtm_define:
        spec.sdtm = read_sdtm_metadata(str(Path(sdtm_define).expanduser()))
    ct_obj = None
    if ct:
        from . import ct as ctmod
        ct_obj = ctmod.load(ct)
    rules_path = cfg.get("adam_rules")
    result = run_validate(spec, _rules(rules_path) if rules_path else None, ig, catalogue_label(rules_path), ct_obj,
                          _pmda(cfg.get("pmda_rules")),
                          tables, read_data([str(Path(d).expanduser()) for d in sdtm_data]) if sdtm_data else None)
    if report_path:
        from .report import write_json, write_xlsx
        (write_json if report_path.lower().endswith(".json") else write_xlsx)(result, str(Path(report_path).expanduser()))
    sev = Counter(f.severity for f in result.findings)
    return {
        "spec": spec.source, "adamig": result.ig, "spec_declares": spec.ig_version or None,
        "controlled_terminology": result.ct or "not checked", "rules": result.catalogue or "built-in checks only",
        "datasets_checked": result.datasets_checked,
        "errors": sev.get("Error", 0), "warnings": sev.get("Warning", 0), "notices": sev.get("Notice", 0),
        "pmda_reject": sum(1 for f in result.findings if "(Reject)" in f.regulators),
        "findings": [{"severity": f.severity, "rule": f.rule, "dataset": f.dataset, "variable": f.variable,
                      "message": f.message, "regulators": f.regulators or None, "cited": f.cited or None}
                     for f in result.findings[:max_findings]],
        "more_findings": max(0, len(result.findings) - max_findings),
        "report": report_path,
    }


@server.tool(description="Explain a rule id from a finding (ADCR-23, DEF-73, CT04, SPC-G03 ...) for an ADaMIG version.")
def explain_rule(rule_id: str, ig: str = "1.3") -> dict:
    rid = rule_id.strip().upper()
    if rid.startswith("ADCR-"):
        path = config.load().get("adam_rules")
        if not path:
            return {"rule": rid, "error": "CDISC ADaM rules not set up"}
        hits = [r for r in _rules(path) if r.ref == rid and r.ig == ig]
        if not hits:
            return {"rule": rid, "error": f"no {rid} in the ADaMIG {ig} rule set"}
        r = hits[0]
        return {"rule": rid, "adamig": ig, "applies_to": r.classes + r.subclasses, "fails_when": r.text,
                "condition": r.condition or None, "cited": r.cited, "checked_on": r.status,
                "interpretation": r.note or None, "legacy_id": r.legacy or None,
                "pmda_equivalent": f"AD{int(r.legacy or r.id):04d}" if (r.legacy or r.id).isdigit() else None}
    families = {"DEF-": "CDISC Define-XML v2.1 Conformance Rules (rule identifier after DEF-)",
                "CT": "Controlled Terminology check against the chosen CDISC CT release",
                "SPC-G": "ADaM standard metadata (standard labels, types, required variables, IG value lists)",
                "SPC-I": "Spec integrity (codelists, methods, keys, origins, value-level metadata)",
                "SPC-R": "Expert review check (Minjoe & Widel, PharmaSUG 2026 DS-134)",
                "SPC-X": "Dataset vs spec consistency", "SPC-V": "Dataset values vs spec codelists",
                "FDA-": "FDA Study Data Technical Conformance Guide / technical rejection criteria",
                "DD": "PMDA Define-XML rule", "OD": "PMDA Define-XML (ODM) rule"}
    for prefix, what in families.items():
        if rid.startswith(prefix):
            return {"rule": rid, "family": what}
    return {"rule": rid, "error": "unknown rule id"}


@server.tool(description="Download a CDISC Controlled Terminology release (YYYY-MM-DD) for later validate calls.")
def fetch_ct(date: str) -> dict:
    from . import ct as ctmod
    log = []
    path = ctmod.fetch(date, log=log.append)
    return {"saved": str(path), "notes": log}


def main() -> None:
    server.run("stdio")
