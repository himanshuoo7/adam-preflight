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
    v.add_argument("spec", help="ADaM define.xml or spec workbook (.xlsx)")
    v.add_argument("--rules", default=os.environ.get(ENV_RULES),
                   help=f"CDISC ADaM Conformance Rules workbook or compiled .json (or set {ENV_RULES})")
    v.add_argument("--ig", help="ADaMIG version to apply (1.0-1.3). Asked for when omitted at a terminal; "
                                "required in pipelines. Never assumed, because the rules differ by version")
    v.add_argument("--sdtm-define", help="SDTM define.xml, enabling ADaM-to-SDTM rules")
    v.add_argument("--template", help="JSON mapping for an Excel template the reader does not recognise")
    v.add_argument("-o", "--out", help="write the report here (.xlsx or .json)")
    v.add_argument("--fail-on", choices=["error", "warning", "never"], default="error",
                   help="exit non-zero when findings at this level exist (default: error)")

    c = sub.add_parser("rules", help="compile the catalogue and show what can run on a spec")
    c.add_argument("catalogue")
    c.add_argument("--save", help="write the compiled rules as JSON (faster to load)")

    a = p.parse_args(argv)
    if a.cmd == "rules":
        rules = load_catalogue(a.catalogue)
        for ig in sorted({r.ig for r in rules}):
            n = Counter(r.status for r in rules if r.ig == ig)
            print(f"ADaMIG {ig}: " + ", ".join(f"{k} {n[k]}" for k in ("spec", "spec+sdtm", "spec+ig", "data", "unsupported")))
        if a.save:
            save_compiled(rules, a.save, a.catalogue)
            print(f"saved {a.save}")
        return 0

    if not a.rules:
        print(f"note: no --rules given (or {ENV_RULES}); running built-in checks only", file=sys.stderr)
    spec = read_spec(a.spec, a.template)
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
    try:
        result = validate(spec, rules, ig, catalogue_label(a.rules))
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
