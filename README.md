# ADaM Preflight

Checks an ADaM specification against the CDISC ADaM Conformance Rules **before any
dataset is programmed**. Pinnacle 21 and CDISC CORE validate finished datasets; by then
a wrong ADSL label or a flag codelist that allows `N` means rework across every
dataset and table. This tool runs the rules a spec can answer on the spec itself.

```sh
python3.12 -m venv .venv && .venv/bin/pip install -e '.[test]'
adam-preflight rules "ADaM Conformance Rules v5.0.xlsx" --save rules-v5.0.json   # once
adam-preflight validate ADaM_define.xml --rules rules-v5.0.json --sdtm-define SDTM_define.xml --ig 1.1 -o report.xlsx
adam-preflight validate adam_spec.xlsx --rules rules-v5.0.json      # at a terminal: asks which ADaMIG version
```

**The ADaMIG version is always the user's choice.** The CDISC rules differ by version
(ABLFL is rule 176 up to 1.1 and rule 494 from 1.2; ONTRTFL's Y-or-null rule exists
only up to 1.1), so nothing is assumed. At a terminal the tool asks, offering the
version the spec declares; in a pipeline `--ig` is required and the run stops (exit 2)
without it. Choosing a version other than the declared one is reported (SPC-I13),
because reviewers validate against the declared version.

Exit code 1 when errors are found (`--fail-on warning|never` to change), so it can
gate a pipeline.

## Inputs

| Input | Notes |
|---|---|
| ADaM define.xml | Define-XML 2.0 and 2.1; ADaMIG version read from the define |
| ADaM spec workbook | Pinnacle 21 template, and sponsor templates whose headers use common names. Sheets are found by their headers, not names. Combined "codelist or format" columns, methods referenced by name, predecessors kept in the comment column, `[MEDDRA]`-style dictionary references and "Date" meaning a SAS date are all handled. Anything else: `--template mapping.json` (`{"sheets": {"My Vars": "variables"}, "columns": {"variables": {"codelist": "CT Ref"}}}`) |
| SDTM define.xml (optional) | Enables the ADaM-to-SDTM rules (same-name labels and types, SDTM-conditional requirements) and predecessor checks |
| Conformance Rules catalogue | The CDISC workbook (free to registered CDISC users) or the JSON `adam-preflight rules --save` writes. Not bundled. |

## What runs

**CDISC rules (`ADCR-<rule id>`).** The catalogue states each rule in regular English
(`TRTxxA is not present` when `TRTxxAN is present`). `adam_preflight/catalogue.py` matches
each rule against a fixed set of templates and compiles it; with v5.0 that is
259 of 699 ADaMIG 1.3 rule rows. The rest need dataset values ("populated",
"one value per", record comparisons) and are reported as such, never guessed.
The **Rule Coverage** sheet lists every rule with what happened to it: ran,
skipped (and why), needs data, or not compiled — plus how an ambiguous sentence was read.

Rule kinds: required/conditional variables (with `xx`/`y`/`*` placeholders and
index arithmetic such as `TRT{xx-1}P`), prohibited variables, allowed and forbidden
values (checked against the codelists and value-level codelists the spec attaches),
label wording, date/time/datetime formats, numeric types, name/label/length limits,
ADSL and SDTM consistency, dataset naming and labels, PARAMCD values.

**Built-in checks.**
- `SPC-I..` integrity: undefined codelists and methods, Derived without a method,
  Predecessor without a source, keys not in the dataset, value-level rows pointing at
  missing variables or PARAMCD values, type clashes with ADSL.
- `SPC-R..` review: the manual checks ADaM experts recommend (Minjoe & Widel,
  PharmaSUG 2026 DS-134), automated as far as a spec allows — derivations that branch
  on PARAMCD (belong in value-level metadata), AVALC without a codelist, Y/N variables
  not named *FL, date formats without DT/TM/DTM names, BDS variables in OCCDS,
  several datasets cut from one SDTM domain without saying which subset each holds.

## Deliberate choices

- **Precision over coverage.** "A and B are not present" is read as "none present";
  IG variables with fixed labels (TRTSDT, EOSDT...) are exempt from the
  `{Start Date}`-style label rules; a rule whose condition hides in the Variable column
  (764) keeps it. Each of these is noted on the coverage sheet.
- **Empty or unclassified datasets** are reported once, not by every rule.
- **Not yet supported:** rules comparing with ADaMIG variable metadata (standard
  labels/types: 18, 200, 590), which need the CDISC Library API; SUPPQUAL-conditional
  rules (640).

## Tests

`pytest` runs everything that needs no catalogue. With `ADAM_PREFLIGHT_RULES` pointing at
the catalogue (xlsx or compiled json) it also checks the public CDISC pilot define
end to end. Fixtures in `tests/fixtures/external` come from pharmaverse/metacore (MIT).
