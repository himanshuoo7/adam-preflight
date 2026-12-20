# ADaM Preflight

Validates ADaM work at both ends: the **specification before any dataset exists**,
and the **datasets** once they do. Every finding cites the rule behind it and, where
a regulator rates it, how PMDA and FDA would.

```sh
python3.12 -m venv .venv && .venv/bin/pip install -e '.[test]'      # add [data] for .sas7bdat
adam-preflight setup ~/standards            # once: finds your downloaded CDISC / PMDA rule files and schemas
adam-preflight ct fetch 2025-03-28          # once per CT version you use

adam-preflight validate adam_spec.xlsx                       # spec stage (asks the ADaMIG and CT versions)
adam-preflight validate define.xml --ig 1.3 --ct 2025-03-28  # define.xml: spec + Define-XML rules
adam-preflight validate submission/adam --ig 1.3 --ct 2025-03-28 --sdtm-data submission/sdtm -o report.xlsx
                                                             # datasets (+ their define.xml if in the folder)
```

The ADaMIG and CT versions are always the user's choice, never assumed: a terminal
session asks (offering what the spec declares), a pipeline must pass `--ig` / `--ct`.
Exit code 1 when errors are found (`--fail-on warning|never`).

## Use it from Claude (MCP)

ADaM Preflight runs as a local MCP server, so an assistant can validate files on your
machine without them leaving it:

```sh
pip install 'adam-preflight[mcp]'
claude mcp add adam-preflight -- adam-preflight mcp         # Claude Code
```

Claude Desktop (`claude_desktop_config.json`):

```json
{"mcpServers": {"adam-preflight": {"command": "adam-preflight", "args": ["mcp"]}}}
```

Tools: `setup_status`, `validate` (spec, define.xml or dataset folder; the ADaMIG
version is a required argument), `explain_rule`, `fetch_ct`.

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

## Inputs the user supplies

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

`pytest` runs without any downloaded files. Point `ADAM_PREFLIGHT_RULES`,
`ADAM_PREFLIGHT_DEFINE_PACKAGES` and `ADAM_PREFLIGHT_PILOT_DATA` at local copies to
also run the catalogue, schema and CDISC-pilot tests.

## Licence

Apache License 2.0; see [LICENSE](LICENSE) and [NOTICE](NOTICE).

ADaM Preflight is an independent project by Vajrra. It is not affiliated with or endorsed by
CDISC, PMDA or the FDA. It does not include CDISC's rule workbooks or standards documents:
each user downloads those from CDISC under CDISC's own terms. Rule numbers and short rule
conditions appear in the code and tests only to identify and test the checks.
