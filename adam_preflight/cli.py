"""Command line: validate an ADaM spec, or inspect the compiled rule catalogue."""
from __future__ import annotations

import argparse
import os
import sys
from collections import Counter

from .api import available_versions, catalogue_label, read_spec, validate
from .catalogue import load_catalogue, save_compiled
from .ig import norm_ig_version
from .readers.define_xml import read_sdtm_metadata
from .report import console, write_json, write_xlsx

ENV_RULES = "ADAM_PREFLIGHT_RULES"
ENV_CT = "ADAM_PREFLIGHT_CT"


def ask_ct(declared: dict, stdin=None, out=None) -> str:
    """Ask which downloaded CT version to apply; Enter skips terminology checks."""
    from .ct import cached_versions, nearest
    stdin, out = stdin or sys.stdin, out or sys.stderr
    if not stdin.isatty():
        return ""
    have = cached_versions()
    dates = sorted({v[:10] for v in declared.values() if v})
    print("Which CDISC Controlled Terminology version does this study use?", file=out)
    if dates:
        print(f"  the spec declares: {', '.join(f'{k} {v}' for k, v in declared.items())}", file=out)
    if not have:
        print("  none downloaded yet (adam-preflight ct fetch <date>); skipping terminology checks", file=out)
        return ""
    print(f"  downloaded: {', '.join(have)}", file=out)
    default = next((nearest(d, have, 3) for d in dates if nearest(d, have, 3)), "")
    print(f"CT version [{default or 'Enter to skip'}]: ", end="", file=out, flush=True)
    answer = stdin.readline().strip()
    return answer or default


def ask_version(declared: str, versions: list[str], rules, stdin=None, out=None) -> str:
    """Ask which ADaMIG version to apply. Only when a person is at the terminal:
    a pipeline gets '' and must pass --ig."""
    stdin, out = stdin or sys.stdin, out or sys.stderr
    if not stdin.isatty():
        return ""
    print("Which ADaMIG version does this spec follow? The CDISC rules differ by version.", file=out)
    for v in versions:
        n = sum(1 for r in rules if r.ig == v and r.status in ("spec", "spec+sdtm")) if rules else 0
        tags = [f"{n} rules checkable on a spec"] if rules else []
        if v == declared:
            tags.append("declared in the spec")
        print(f"  {v}" + (f"  ({'; '.join(tags)})" if tags else ""), file=out)
    prompt = f"ADaMIG version [{declared}]: " if declared in versions else "ADaMIG version: "
    for _ in range(3):
        print(prompt, end="", file=out, flush=True)
        answer = stdin.readline().strip()
        chosen = norm_ig_version(answer) if answer else (declared if declared in versions else "")
        if chosen in versions:
            return chosen
        print(f"  please enter one of {', '.join(versions)}", file=out)
    return ""


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="adam-preflight", description="Validate an ADaM specification before any dataset exists.")
    sub = p.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("validate", help="check a spec (define.xml or Excel)")
    v.add_argument("spec", help="ADaM define.xml, spec workbook (.xlsx), or a folder of datasets (with or without define.xml)")
    v.add_argument("--data", nargs="+", help="ADaM datasets (xpt, sas7bdat, Dataset-JSON, csv, xlsx files or folders) to check")
    v.add_argument("--sdtm-data", nargs="+", help="SDTM datasets, for ADaM-to-SDTM data rules (USUBJID in DM, --SEQ traceability...)")
    v.add_argument("--pmda", help="PMDA Study Data Validation Rules workbook (default: from 'adam-preflight setup')")
    v.add_argument("--rules", default=os.environ.get(ENV_RULES),
                   help=f"CDISC ADaM Conformance Rules workbook or compiled .json (or set {ENV_RULES})")
    v.add_argument("--ig", help="ADaMIG version to apply (1.0-1.3). Asked for when omitted at a terminal; "
                                "required in pipelines. Never assumed, because the rules differ by version")
    v.add_argument("--sdtm-define", help="SDTM define.xml, enabling ADaM-to-SDTM rules")
    v.add_argument("--template", help="JSON mapping for an Excel template the reader does not recognise")
    v.add_argument("--ct", default=os.environ.get(ENV_CT),
                   help=f"CDISC CT version (YYYY-MM-DD) to check codelists against; see 'adam-preflight ct list' (or set {ENV_CT})")
    v.add_argument("-o", "--out", help="write the report here (.xlsx or .json)")
    v.add_argument("--fail-on", choices=["error", "warning", "never"], default="error",
                   help="exit non-zero when findings at this level exist (default: error)")

    t = sub.add_parser("ct", help="list or download CDISC Controlled Terminology versions")
    t.add_argument("action", choices=["list", "fetch"])
    t.add_argument("date", nargs="?", help="release date for fetch, e.g. 2025-03-28")

    ds = sub.add_parser("define-schemas", help="point the tool at CDISC Define-XML release packages (for schema checks)")
    ds.add_argument("folder", help="folder holding the unzipped Define-XML v2.0 / v2.1 packages")
    su = sub.add_parser("setup", help="find your downloaded rule files (CDISC ADaM and Define-XML rules, PMDA rules, "
                                      "Define-XML schemas) in a folder and remember them")
    su.add_argument("folder")

    sub.add_parser("mcp", help="run as an MCP server on stdio (for Claude and other MCP clients)")
    mi = sub.add_parser("mcp-install", help="register the MCP server with Claude Desktop, Claude Code or Cursor")
    mi.add_argument("--client", choices=["claude-desktop", "claude-code", "cursor", "print"], default="claude-desktop",
                    help="where to register it (default: claude-desktop); 'print' only shows the JSON entry")

    c = sub.add_parser("rules", help="compile the catalogue and show what can run on a spec")
    c.add_argument("catalogue")
    c.add_argument("--save", help="write the compiled rules as JSON (faster to load)")

    a = p.parse_args(argv)
    if a.cmd == "mcp":
        try:
            from .mcp_server import main as serve
        except ImportError:
            print("error: the MCP server needs the mcp package: pip install 'adam-preflight[mcp]'", file=sys.stderr)
            return 2
        serve()
        return 0
    if a.cmd == "mcp-install":
        from .mcp_install import install
        return install(a.client)
    if a.cmd == "ct":
        from . import ct as ctmod
        if a.action == "fetch":
            if not a.date:
                print("error: give a release date, e.g. adam-preflight ct fetch 2025-03-28", file=sys.stderr)
                return 2
            print(f"downloaded {ctmod.fetch(a.date)}")
            return 0
        print("downloaded: " + (", ".join(ctmod.cached_versions()) or "none"))
        try:
            print("available: " + ", ".join(ctmod.remote_versions()))
        except Exception as e:
            print(f"available: (could not reach GitHub: {e})")
        return 0
    if a.cmd == "setup":
        from . import config
        found = config.scan(a.folder)
        if not found:
            print(f"error: nothing recognised under {a.folder}", file=sys.stderr)
            return 2
        config.save(found)
        labels = {"adam_rules": "CDISC ADaM Conformance Rules", "define_rules": "CDISC Define-XML Conformance Rules",
                  "pmda_rules": "PMDA Study Data Validation Rules"}
        for k, v in found.items():
            if k == "define_schemas":
                for ver, path in sorted(v.items()):
                    print(f"Define-XML {ver} schema: {path}")
            else:
                print(f"{labels.get(k, k)}: {v}")
        for k, lbl in labels.items():
            if k not in found and k != "define_rules":
                print(f"not found: {lbl}")
        return 0
    if a.cmd == "define-schemas":
        from .definechecks import find_schemas, save_schemas
        found = find_schemas(a.folder)
        if not found:
            print(f"error: no define2-0-0.xsd, define2-1-0.xsd or arm1-0-0.xsd under {a.folder}", file=sys.stderr)
            return 2
        save_schemas(found)
        for k, v in sorted(found.items()):
            print(f"Define-XML {k}: {v}")
        return 0
    if a.cmd == "rules":
        rules = load_catalogue(a.catalogue)
        for ig in sorted({r.ig for r in rules}):
            n = Counter(r.status for r in rules if r.ig == ig)
            print(f"ADaMIG {ig}: " + ", ".join(f"{k} {n[k]}" for k in ("spec", "spec+sdtm", "spec+ig", "data", "unsupported")))
        if a.save:
            save_compiled(rules, a.save, a.catalogue)
            print(f"saved {a.save}")
        return 0

    from . import config
    cfg = config.load()
    a.rules = a.rules or cfg.get("adam_rules")
    pmda_path = a.pmda or cfg.get("pmda_rules")
    if not a.rules:
        print(f"note: no CDISC ADaM rules (--rules, {ENV_RULES} or 'adam-preflight setup'); "
              "running the other checks only", file=sys.stderr)
    from pathlib import Path
    from .data import read_data
    data = read_data(a.data) if a.data else None
    if Path(a.spec).is_dir():  # a folder of datasets, maybe with its define.xml
        data = read_data([a.spec])
        define = next((p for p in Path(a.spec).iterdir() if p.name.lower() == "define.xml"), None)
        if define is not None:
            a.spec = str(define)
    if Path(a.spec).is_dir():
        from .datacheck import spec_from_tables
        spec = spec_from_tables(data, f"{a.spec} (datasets)")
    else:
        spec = read_spec(a.spec, a.template)
    sdtm_data = read_data(a.sdtm_data) if a.sdtm_data else None
    if a.sdtm_define:
        spec.sdtm = read_sdtm_metadata(a.sdtm_define)
    rules = load_catalogue(a.rules) if a.rules else None
    versions = available_versions(rules)
    ig = a.ig or ask_version(spec.ig_version, versions, rules)
    if not ig:
        declared = f" (the spec declares {spec.ig_version})" if spec.ig_version else " (the spec does not declare one)"
        print(f"error: choose the ADaMIG version with --ig {{{','.join(versions)}}}{declared}; "
              "rules differ by version, so it is never assumed", file=sys.stderr)
        return 2
    ct = None
    ct_date = a.ct or ask_ct(spec.ct_versions)
    if ct_date:
        from . import ct as ctmod
        try:
            ct = ctmod.load(ct_date)
        except FileNotFoundError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
    try:
        from .regulators import Pmda
        pmda = Pmda(pmda_path) if pmda_path else None
        result = validate(spec, rules, ig, catalogue_label(a.rules), ct, pmda, data, sdtm_data)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(console(result))
    if a.out:
        (write_json if a.out.lower().endswith(".json") else write_xlsx)(result, a.out)
        print(f"report: {a.out}")
    sev = {f.severity for f in result.findings}
    if a.fail_on == "error" and "Error" in sev:
        return 1
    if a.fail_on == "warning" and sev & {"Error", "Warning"}:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
