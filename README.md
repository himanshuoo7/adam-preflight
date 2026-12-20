# ADaM Preflight

<!-- mcp-name: io.github.himanshuoo7/adam-preflight -->

Validates ADaM work at both ends: the **specification before any dataset exists**,
and the **datasets** once they do. Every finding cites the rule behind it and, where
a regulator rates it, how PMDA and FDA would.

Open source (Apache 2.0). It runs on your own machine: specs and datasets are never uploaded.
Built by [Vajrra](https://vajrra.ai/preflight.html); its results on the CDISC pilot study are on the
[proof page](https://vajrra.ai/preflight-proof.html).

## Install

Needs Python 3.11 or later. In a virtual environment:

```sh
# macOS / Linux
python3 -m venv ~/.adam-preflight/venv
~/.adam-preflight/venv/bin/pip install adam-preflight
~/.adam-preflight/venv/bin/adam-preflight --help
```

```powershell
# Windows (PowerShell)
py -m venv $HOME\.adam-preflight\venv
& $HOME\.adam-preflight\venv\Scripts\pip install adam-preflight
& $HOME\.adam-preflight\venv\Scripts\adam-preflight --help
```

With [uv](https://docs.astral.sh/uv/): `uv tool install adam-preflight`, or run the MCP server
without installing anything: `uvx adam-preflight mcp`.
Add the `data` extra (`adam-preflight[data]`) to read `.sas7bdat` files; XPT, Dataset-JSON,
CSV and Excel need nothing extra. If PyPI is blocked on your network, install a release
archive instead: `pip install https://github.com/himanshuoo7/adam-preflight/archive/refs/tags/v0.3.1.zip`.

## Use it from Claude (MCP)

One command registers ADaM Preflight with your assistant. It writes the full path of the
Python it was installed into, because desktop apps don't see your shell's PATH:

```sh
adam-preflight mcp-install                        # Claude Desktop, then restart it
adam-preflight mcp-install --client claude-code   # Claude Code
adam-preflight mcp-install --client cursor        # Cursor
adam-preflight mcp-install --client print         # any other MCP client: prints the JSON entry
```

It is also listed in the [MCP Registry](https://registry.modelcontextprotocol.io/) as
`io.github.himanshuoo7/adam-preflight`, so clients that browse the registry can add it directly.

Then ask, for example: *"Check ~/study/adam/adam_spec.xlsx against ADaMIG 1.3 and CT 2025-03-28,
and explain the errors."* Tools: `setup_status`, `validate` (spec, define.xml or dataset folder;
the ADaMIG version is a required argument), `explain_rule`, `fetch_ct`.

## Try it in a minute

Validate the free sample ADaM datasets (ADSL, ADVS, ADTTE, ADAE) from
[Vajrra's ADaM guide](https://vajrra.ai/blog/adam-guide.html#samples):

```sh
curl -LO https://vajrra.ai/assets/examples/adam/adam-sample-datasets.zip
unzip adam-sample-datasets.zip -d samples
adam-preflight validate samples --ig 1.3
```

## Add the CDISC rules

Out of the box, ADaM Preflight runs its built-in checks against the ADaM standards' own
metadata. For the full CDISC ADaM Conformance Rules, PMDA ratings and Define-XML checks,
download the rule files yourself (they are not redistributed here) and point the tool at them once:

1. With a free [CDISC account](https://www.cdisc.org/), download the
   [ADaM Conformance Rules v5.0](https://www.cdisc.org/standards/foundational/adam/adam-conformance-rules-v5-0)
   workbook, and optionally the Define-XML release packages and Define-XML conformance rules.
2. Optionally, download the PMDA Study Data Validation Rules workbook from pmda.go.jp.
3. Put them in one folder and run `adam-preflight setup <folder>`.
4. Fetch the Controlled Terminology release your study uses: `adam-preflight ct fetch 2025-03-28`.

## Command line

```sh
adam-preflight validate adam_spec.xlsx                       # spec stage (asks the ADaMIG and CT versions)
adam-preflight validate define.xml --ig 1.3 --ct 2025-03-28  # define.xml: spec + Define-XML rules
adam-preflight validate submission/adam --ig 1.3 --ct 2025-03-28 --sdtm-data submission/sdtm -o report.xlsx
                                                             # datasets (+ their define.xml if in the folder)
```

The ADaMIG and CT versions are always the user's choice, never assumed: a terminal
session asks (offering what the spec declares), and a pipeline must pass `--ig` / `--ct`.
Exit code 1 when errors are found (`--fail-on warning|never`).

## What is checked

| Layer | Source | Ids |
|---|---|---|
| ADaM conformance, spec and data | CDISC ADaM Conformance Rules (v5.0: compiled from the rule text; 256 spec-checkable and **all 439 data rules** for ADaMIG 1.3) | `ADCR-n` |
| ADaM standard metadata | ADaMIG 1.0–1.3, OCCDS, ADAE, TTE, MD, NCA, popPK (CDISC Library content, bundled) — standard labels and types, required variables, IG value lists, non-standard variables | `SPC-G` |
| Controlled Terminology | CDISC CT for the chosen release (SDTM, ADaM, Define-XML packages) — terms, case, synonyms, extensions, NCI codes, bindings | `CT0n` |
| Define-XML | XSD schemas (135 schema rules) + 79 of CDISC's 90 Define-XML specification rules (rest: SDTM-only, via CT, or data) | `DEF-n` |
| Regulators | PMDA Validation Rules (severity on every finding, incl. Reject; 23 PMDA-only Define-XML checks); FDA technical rejection 1736 and conformance-guide expectations | `DDnnnn` `ODnnnn` `FDA-` |
| Integrity and expert review | spec contradictions; the manual checks of Minjoe & Widel (PharmaSUG 2026) | `SPC-I` `SPC-R` |
| Datasets vs spec | variables, types, lengths, labels, codelist and value-level values, key uniqueness | `SPC-X` `SPC-V` |

Data: SAS XPT v5 (own reader: IBM floats, special missing values, attributes),
SAS7BDAT, Dataset-JSON 1.0/1.1, CSV, Excel. With SDTM datasets: USUBJID in DM,
--SEQ traceability, SDTM values copied into ADaM, ADSL vs DM.

The report (xlsx/json) has the findings with PMDA/FDA ratings, a coverage sheet
listing every catalogue rule with what happened to it and how an ambiguous sentence
was read, and the non-standard variables to review.

## Why the rule files are not included

CDISC distributes its rule workbooks and Define-XML packages to registered users, and
PMDA publishes its rules on pmda.go.jp; none are bundled. Put them in one folder and
run `adam-preflight setup <folder>`. CT packages are fetched on demand
(`adam-preflight ct fetch`) from the files CDISC ships with CDISC CORE.

## Design choices

- **Precision over coverage**: ambiguous rule sentences are read conservatively and
  the reading is shown; a finding reported by an official rule and a built-in check
  appears once, under the official id; "could not be checked" is said, not hidden.
- **No silent defaults** for versions; anything skipped is reported with the reason.
- Data in pickles from CORE is loaded only through an unpickler that refuses code.

## Tests

From a clone: `python3 -m venv .venv && .venv/bin/pip install -e '.[test,mcp]' && .venv/bin/pytest`.
The suite runs without any downloaded files. Point `ADAM_PREFLIGHT_RULES`,
`ADAM_PREFLIGHT_DEFINE_PACKAGES` and `ADAM_PREFLIGHT_PILOT_DATA` at local copies to
also run the catalogue, schema and CDISC-pilot tests.

## Licence

Apache License 2.0; see [LICENSE](LICENSE) and [NOTICE](NOTICE).

ADaM Preflight is an independent project by Vajrra. It is not affiliated with or endorsed by
CDISC, PMDA or the FDA. It does not include CDISC's rule workbooks or standards documents:
each user downloads those from CDISC under CDISC's own terms. Rule numbers and short rule
conditions appear in the code and tests only to identify and test the checks.

## Contributing

Issues and pull requests are welcome. Run `pytest` before sending a change; please don't
commit CDISC or PMDA rule workbooks or their compiled JSON.
