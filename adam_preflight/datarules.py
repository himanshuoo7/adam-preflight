"""The catalogue's dataset-value rules: compiled from their text, run on tables.

Like catalogue.py, each rule's failure criterion and condition are matched against
fixed templates (the catalogue's phrasing is regular); a rule whose sentence fits no
template stays "data, not compiled" and is listed as such. Findings are aggregated
per rule, dataset and variable, with the number of records and a few examples.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict

from .data import Table, populated
from .patterns import has_placeholder, instantiate, matches

V = r"(\*?[A-Z][A-Za-z0-9{}\-]*\*?|\*[A-Za-z0-9]+)"


def _pop_cond(cond: str):
    """'A is populated', 'A and B are populated', 'On rows where both A and B are both
    populated', 'Considering only those rows on which both A and B are populated'
    -> list of variables that must be populated (or None if not that kind)."""
    c = cond.strip().rstrip(".")
    if not c:
        return []
    c = re.sub(r"^(On rows where|Considering only those rows on which)\s+", "", c)
    c = c.replace("both ", "").replace(" both", "")
    m = re.fullmatch(rf"{V}(?:,? and {V})? (?:is|are) populated", c)
    if m:
        return [x for x in m.groups() if x]
    return None


def compile_data(text: str, cond: str, var: str):
    """(kind, params, note) for a dataset-value rule, or None."""
    t = text.strip().rstrip(".")
    device = False
    if t.startswith("Within a given value of PARAMCD for a combination of device and subject, "):
        rest = t.split(", ", 1)[1]
        if rest.startswith(("CHG ", "PCHG ", "BCHG ", "PBCHG ")):
            t, device = rest, True  # row-level formulas: the grouping does not change them
    cond = re.sub(r"^USUBJID and SPDEVID are present,? and ", "", cond.strip())
    if cond.strip().startswith("USUBJID and SPDEVID are present"):
        cond = ""
    t = re.sub(r"^Within a given value of PARAMCD for a subject, (BCHG|PBCHG)", r"\1", t)
    pc = _pop_cond(cond)

    # ---- populated together
    m = re.fullmatch(rf"{V} is not populated", t)
    if m and pc is not None:
        return "d_populated", {"targets": [m.group(1)], "mode": "all", "when": pc}, ""
    m = re.fullmatch(rf"Neither {V} nor {V} is populated", t)
    if m and pc is not None:
        return "d_populated", {"targets": [m.group(1), m.group(2)], "mode": "any", "when": pc}, ""
    m = re.fullmatch(rf"{V} and {V} are not populated", t)
    if m and pc is not None:
        return "d_populated", {"targets": [m.group(1), m.group(2)], "mode": "any", "when": pc}, "fails when both are empty"
    m = re.fullmatch(rf"{V} is not populated or {V} is not populated", t)
    if m and pc is not None:
        return "d_populated", {"targets": [m.group(1), m.group(2)], "mode": "all", "when": pc}, ""
    m = re.fullmatch(rf"{V} is present and not populated", t)
    if m and pc is not None:
        return "d_populated", {"targets": [m.group(1)], "mode": "all", "when": pc, "if_present": True}, ""
    m = re.fullmatch(rf"On a given record, {V} is populated and {V} is not populated", t)
    if m:
        return "d_populated", {"targets": [m.group(2)], "mode": "all", "when": [m.group(1)]}, ""

    # ---- one value of A per value of B
    scope, body = "dataset", t
    sm = re.match(r"^Within (a dataset|a study|a parameter|a subject|a given value of (\w+)(?: for a subject| for a combination of device and subject)?|a value of (\w+)),\s*(.*)$", t)
    group: list[str] = []
    if sm:
        s = sm.group(1)
        body = sm.group(4)
        if s == "a study":
            scope = "study"
        elif s == "a parameter":
            group = ["PARAMCD"]
        elif s == "a subject":
            group = ["USUBJID"]
        elif sm.group(2):
            group = [sm.group(2)] + (["USUBJID"] if "for a subject" in s else []) + \
                (["USUBJID", "SPDEVID"] if "device" in s else [])
        elif sm.group(3):
            group = [sm.group(3)]
    body = body[:1].upper() + body[1:]
    m = re.fullmatch(rf"There is more than one value of {V} for a given value of {V}", body)
    m2 = re.fullmatch(r"There is more than one value of a variable which has a suffix of (\w+) for a given value of a "
                      r"variable with the same root name and suffix of (\w+)", body)
    m3 = re.fullmatch(rf"There is more than one value of {V}", body)
    if m or m2 or m3:
        a, b = (m.group(1), m.group(2)) if m else (f"*{m2.group(1)}", f"*{m2.group(2)}") if m2 else (m3.group(1), None)
        rows_need = None
        gm = re.fullmatch(r"Within a given value of (\w+)", cond.strip().rstrip("."))
        pres = re.fullmatch(r"(\w+) is present", cond.strip())
        if pres:  # rule 346: applies when R2AyLO exists; values are compared on all rows
            return "d_one_value", {"a": a, "b": b, "group": group, "scope": scope, "when": [], "if_present": pres.group(1)}, ""
        if gm:
            group = group + [gm.group(1)]
            rows_need = []
        else:
            rows_need = pc
        if rows_need is None:
            return None
        return "d_one_value", {"a": a, "b": b, "group": group, "scope": scope, "when": rows_need}, ""

    # ---- comparisons
    m = re.fullmatch(r"A variable with a suffix of (\w+) has a value greater than a value of a variable with the same root and a suffix of (\w+)", t)
    if m:
        return "d_greater", {"a": "*" + m.group(1), "b": "*" + m.group(2)}, ""
    m = re.fullmatch(rf"The value of {V} is greater than the value of {V}", t)
    if m:
        return "d_greater", {"a": m.group(1), "b": m.group(2)}, ""
    if t in ("Date values are different", "Time values are different"):
        return "d_dtm_parts", {"part": "date" if t.startswith("Date") else "time"}, ""

    # ---- baseline
    m = re.fullmatch(rf"{V} is not equal to {V} where ABLFL is equal to Y for a given value of PARAMCD(?: and BASETYPE)?(?: for a subject| for a combination of device and subject)?", t)
    if m:
        need_bt = "BASETYPE is not present" not in cond
        return "d_baseline_equal", {"base": m.group(1), "value": m.group(2),
                                    "basetype": "present" if need_bt and "BASETYPE" in cond else "absent" if not need_bt else "any"}, ""
    m = re.fullmatch(r"Within a given PARAMCD( and BASETYPE)? for (?:a subject|a combination of device and subject), more than one record has ABLFL equal to Y", t)
    if m:
        return "d_one_baseline", {"basetype": bool(m.group(1)), "device": "device" in t}, ""
    m = re.fullmatch(r"Within a given value of PARAMCD for (?:a subject|a combination of device and subject),? there is not at least one record with ABLFL equal to Y", t)
    if m:
        bm = re.search(r"(BASEC|BASE) is populated", cond)
        return "d_has_baseline", {"when": bm.group(1) if bm else "BASE", "device": "device" in t}, ""

    # ---- arithmetic
    if t == "CHG is not equal to AVAL - BASE":
        return "d_arith", {"target": "CHG", "op": "diff", "a": "AVAL", "b": "BASE"}, "equal after rounding to the stored precision"
    if t == "PCHG is not equal to ((AVAL - BASE)/BASE)*100":
        return "d_arith", {"target": "PCHG", "op": "pct", "a": "AVAL", "b": "BASE"}, "equal after rounding to the stored precision"
    if t == "BCHG is not equal to BASE-AVAL":
        return "d_arith", {"target": "BCHG", "op": "diff", "a": "BASE", "b": "AVAL"}, "equal after rounding to the stored precision"
    if t == "PBCHG is not equal to ((BASE-AVAL)/AVAL)*100":
        return "d_arith", {"target": "PBCHG", "op": "pct", "a": "BASE", "b": "AVAL"}, "equal after rounding to the stored precision"
    m = re.fullmatch(rf"{V} is not equal to {V} divided by {V}", t)
    if m:
        return "d_arith", {"target": m.group(1), "op": "ratio", "a": m.group(2), "b": m.group(3)}, "equal after rounding to the stored precision"

    # ---- single values
    if t == "Variable has a value of zero" and cond.startswith("Variable with a suffix of"):
        return "d_value", {"pat": "*" + cond.split()[-1], "test": "zero"}, ""
    m = re.fullmatch(r"The value of (\w+) is not a positive integer or 0", t)
    if m:
        return "d_value", {"pat": m.group(1), "test": "nonneg_int"}, ""
    m = re.fullmatch(r"There is more than one record for a unique value of (\w+)", t)
    if m:
        return "d_unique", {"var": m.group(1)}, ""
    m = re.fullmatch(r"A variable with a suffix of (\w+) is not equal to (1|0|null)", t)
    mc = re.match(r"Variable with a suffix of (\w+) is present and equal to (\w+), and a variable with the same root", cond)
    if m and mc:
        return "d_pair_value", {"target": m.group(1), "expect": m.group(2), "source": mc.group(1), "when": mc.group(2)}, ""
    m = re.fullmatch(r"(\w+) is not equal to (\w+)", t)
    mc = re.fullmatch(r"(\w+) is equal to (\w+)", cond.strip())
    if m and mc:
        return "d_implies", {"target": m.group(1), "value": m.group(2), "if_var": mc.group(1), "if_value": mc.group(2)}, ""

    m = re.fullmatch(rf"{V} is not equal to (\w+) or (\w+)", t)
    if m and pc is not None:  # SMQzzSC: BROAD or NARROW; SMQzzSCN: 1 or 2
        return "d_allowed", {"pat": m.group(1), "values": [m.group(2), m.group(3)], "when": pc}, ""
    if t == "Variable is not equal to the maximum value of all TRxxEDT variables":
        return "d_max_of", {"var": var or "TRTEDT", "pat": "TRxxEDT"}, ""
    m = re.fullmatch(rf"{V} is greater than the value of {V}", t)
    if m:
        return "d_greater", {"a": m.group(1), "b": m.group(2)}, ""
    m = re.fullmatch(r"Within (\w+) there is more than one record for unique values of (\w+) and (\w+)", t)
    if m:
        return "d_unique", {"var": m.group(2), "also": m.group(3), "dataset": m.group(1)}, ""
    m = re.fullmatch(r"The value of (\w+) does not match a value in an ADSL variable (\w+), where w is .*", t)
    if m:
        return "d_in_adsl_set", {"var": m.group(1), "pat": m.group(2)}, ""
    m = re.fullmatch(rf"On a given record, the value of {V} is not equal to the value of variable {V} where xx equals the value of (\w+) and w equals the value of (\w+)", t)
    if m:
        return "d_index_lookup", {"a": m.group(1), "b": m.group(2), "index": "xx", "by": m.group(3), "index2": "w", "by2": m.group(4)}, ""
    m = re.fullmatch(rf"On a given record, APHASEN is not present and the value of {V} is not equal to the value of at least one {V} variable", t)
    if m:
        return "d_any_of", {"a": m.group(1), "pat": m.group(2), "unless": "APHASEN"}, ""

    m = re.fullmatch(r"(\w+) is not present", t)
    mc = re.fullmatch(r"(\w+) is equal to (\w+) for at least one record", cond.strip())
    if m and mc:
        return "d_present_if_value", {"target": m.group(1), "var": mc.group(1), "value": mc.group(2)}, ""
    mc = re.fullmatch(r"(\w+)\.(\w+) is present and populated on at least one record", cond.strip())
    if m and mc:
        return "d_present_if_sdtm", {"target": m.group(1), "domain": mc.group(1), "var": mc.group(2)}, "needs the SDTM datasets"
    m = re.fullmatch(r"For every unique (?:combination of a w value of ASPER and xx value of APERIOD|(xx) value of APERIOD|(w) value of ASPER) "
                     r"in BDS or OCCDS datasets, there is not a variable PxxSw", t)
    if m:
        return "d_period_vars", {"mode": "xx" if m.group(1) else "w" if m.group(2) else "both"}, ""
    if t == "A value of AD*.--SEQ is not a value of --.--SEQ":
        return "d_seq_trace", {}, "needs the SDTM datasets"
    if t.startswith("An SDTM variable present in an ADaM dataset has a value that does not equal"):
        return "d_sdtm_copy", {}, "needs the SDTM datasets; records matched on USUBJID and --SEQ"
    if t.startswith("A variable in the ADaM IG and a variable in ADSL with the same name do not have identical values"):
        return "d_adsl_copy", {}, ""

    # ---- across datasets
    m = re.fullmatch(r"The values of USUBJID are not present in ADSL", t)
    if m:
        return "d_in_adsl", {}, ""
    m = re.fullmatch(r"(\w+)\.(\w+) is not equal to (\w+)\.(\w+)", t)
    mc = re.fullmatch(r"The value of (\w+)\.(\w+) is equal to the value of (\w+)\.(\w+)", cond.strip())
    if m and mc:
        return "d_join_equal", {"left": m.group(1), "lvar": m.group(2), "right": m.group(3), "rvar": m.group(4),
                                "lkey": mc.group(2), "rkey": mc.group(4)}, "needs the SDTM datasets"
    if t == "The value is not present in SDTM.DM":
        return "d_in_dm", {"var": var or "USUBJID"}, "needs the SDTM datasets"

    # ---- period / phase lookups
    m = re.fullmatch(rf"On a given record, the value of {V} is not equal to the value of variable {V} where (xx|w) equals the value of (\w+)", t)
    if m:
        return "d_index_lookup", {"a": m.group(1), "b": m.group(2), "index": m.group(3), "by": m.group(4)}, ""
    m = re.fullmatch(rf"On a given record, APHASEN is present and the value of {V} is not equal to the value of variable {V} where w equals the value of APHASEN", t)
    if m:
        return "d_index_lookup", {"a": m.group(1), "b": m.group(2), "index": "w", "by": "APHASEN"}, ""
    m = re.fullmatch(r"The value of (\w+) does not have a corresponding (xx) component of a (\w+) variable in ADSL", t)
    if m:
        gt = re.search(r"greater than (\d+)", cond)
        return "d_index_exists", {"by": m.group(1), "pat": m.group(3), "min": int(gt.group(1)) + 1 if gt else 1}, ""
    m = re.fullmatch(r"(?:Variable|(\w+)) is not equal to at least one value of the (?:IG-defined )?character (planned|actual) treatment variables in ADSL(?: defined in the IG)?", t)
    if m:
        target = m.group(1) or (var or ("TRTP" if m.group(2) == "planned" else "TRTA"))
        return "d_in_adsl_set", {"var": target, "pat": "TRTxxP" if m.group(2) == "planned" else "TRTxxA"}, ""
    m = re.fullmatch(r"Within (?:a dataset|a given value of (\w+)), (\w+) is populated for at least one record and is not populated for at least one record", t)
    if m:
        return "d_all_or_none", {"var": m.group(2), "group": [m.group(1)] if m.group(1) else []}, ""
    return None


# ================================================================== execution

def _row_ok(table: Table, need: list[str], i: int, caps: dict) -> bool:
    return all(table.has(instantiate(n, caps)) and populated(table.col(instantiate(n, caps))[i]) for n in need)


def _subj(table: Table, i: int) -> str:
    return str(table.col("USUBJID")[i]) if table.has("USUBJID") else f"row {i + 1}"


def _bindings(table: Table, pats: list[str]) -> list[dict]:
    """Every way the placeholders in a set of patterns bind to variables of the table."""
    pats = [p for p in pats if p]
    ph = [p for p in pats if has_placeholder(p)]
    if not ph:
        return [{}]
    out = []
    for _, caps in matches(ph[0], table.columns):
        if all(table.has(instantiate(p, caps)) for p in ph[1:] if not has_placeholder(instantiate(p, caps))):
            out.append(caps)
    return out


def _fmt(v):
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _equalish(actual, expected) -> bool:
    """actual equals expected, or equals it rounded to the precision actual was stored with."""
    if actual is None or expected is None:
        return actual is None and expected is None
    if abs(actual - expected) <= 1e-9 * max(1.0, abs(expected)):
        return True
    return any(abs(actual - round(expected, k)) <= 1e-9 * max(1.0, abs(expected)) for k in range(0, 9))


def run(rule, kind: str, p: dict, table: Table, tables: dict[str, Table], sdtm: dict[str, Table] | None):
    """Yield (variable, records failing, examples) for one table."""
    n = table.nrows
    if kind == "d_populated":
        for caps in _bindings(table, p["targets"] + p["when"]):
            targets = [instantiate(t, caps) for t in p["targets"]]
            when = [instantiate(w, caps) for w in p["when"]]
            if any(has_placeholder(x) for x in targets + when):
                continue
            if not all(table.has(w) for w in when) or not any(table.has(t) for t in targets):
                continue  # presence is the spec rules' job
            bad = []
            for i in range(n):
                if not all(populated(table.col(w)[i]) for w in when):
                    continue
                filled = [table.has(t) and populated(table.col(t)[i]) for t in targets]
                fail = not any(filled) if p["mode"] == "any" else not all(filled)
                if fail:
                    bad.append(i)
            if bad:
                yield targets[0], bad, [f"{_subj(table, i)}: {', '.join(targets)} empty while {', '.join(when) or 'always'} set" for i in bad[:3]]

    elif kind == "d_one_value":
        group = [g for g in p["group"] if g]
        if p.get("if_present") and not any(True for _ in matches(p["if_present"], table.columns)):
            return
        for caps in _bindings(table, [p["a"], p["b"]] + p["when"]):
            a = instantiate(p["a"], caps)
            b = instantiate(p["b"], caps) if p["b"] else None
            need = [instantiate(w, caps) for w in p["when"]]
            cols = [a] + ([b] if b else []) + group + need
            if any(has_placeholder(c) or not table.has(c) for c in cols):
                continue
            seen: dict[tuple, set] = defaultdict(set)
            rows: dict[tuple, list] = defaultdict(list)
            for i in range(n):
                if not all(populated(table.col(x)[i]) for x in need):
                    continue
                key = tuple(table.col(g)[i] for g in group) + ((table.col(b)[i],) if b else ())
                seen[key].add(table.col(a)[i])
                rows[key].append(i)
            bad_keys = [k for k, v in seen.items() if len(v) > 1]
            if bad_keys:
                bad = [i for k in bad_keys for i in rows[k]]
                ex = [f"{'/'.join(_fmt(x) for x in k) or '(dataset)'}: {a} = {', '.join(sorted(_fmt(x) for x in seen[k]))}"
                      for k in bad_keys[:3]]
                yield a, bad, ex

    elif kind == "d_greater":
        for caps in _bindings(table, [p["a"]]):
            a = instantiate(p["a"], caps)
            b = instantiate(p["b"], caps)
            if not (table.has(a) and table.has(b)):
                continue
            bad = [i for i in range(n) if populated(table.col(a)[i]) and populated(table.col(b)[i])
                   and isinstance(table.col(a)[i], float) and table.col(a)[i] > table.col(b)[i]]
            if bad:
                yield a, bad, [f"{_subj(table, i)}: {a} {_fmt(table.col(a)[i])} > {b} {_fmt(table.col(b)[i])}" for i in bad[:3]]

    elif kind == "d_dtm_parts":
        suffix = "DT" if p["part"] == "date" else "TM"
        for v in [c for c in table.columns if c.endswith("DTM")]:
            other = v[:-3] + suffix
            if not table.has(other):
                continue
            bad = []
            for i in range(n):
                dtm, x = table.col(v)[i], table.col(other)[i]
                if isinstance(dtm, float) and isinstance(x, float):
                    part = math.floor(dtm / 86400) if suffix == "DT" else round(dtm % 86400)
                    if abs(part - x) > 0.5:
                        bad.append(i)
            if bad:
                yield other, bad, [f"{_subj(table, i)}: {other} {_fmt(table.col(other)[i])} vs {v} {_fmt(table.col(v)[i])}" for i in bad[:3]]

    elif kind == "d_baseline_equal":
        bt = table.has("BASETYPE")
        if (p["basetype"] == "present" and not bt) or (p["basetype"] == "absent" and bt):
            return
        for caps in _bindings(table, [p["base"], p["value"]]):
            base, val = instantiate(p["base"], caps), instantiate(p["value"], caps)
            if not (table.has(base) and table.has(val) and table.has("ABLFL")):
                continue
            bad = [i for i in range(n) if table.col("ABLFL")[i] == "Y" and populated(table.col(base)[i])
                   and table.col(base)[i] != table.col(val)[i]]
            if bad:
                yield base, bad, [f"{_subj(table, i)} {table.col('PARAMCD')[i] if table.has('PARAMCD') else ''}: "
                                  f"{base} {_fmt(table.col(base)[i])} vs {val} {_fmt(table.col(val)[i])} on the baseline record" for i in bad[:3]]

    elif kind == "d_one_baseline":
        if not (table.has("ABLFL") and table.has("PARAMCD")) or (p["basetype"] and not table.has("BASETYPE")) \
                or (not p["basetype"] and table.has("BASETYPE")):
            return
        keys = ["USUBJID", "PARAMCD"] + (["BASETYPE"] if p["basetype"] else []) + (["SPDEVID"] if p["device"] else [])
        if not all(table.has(k) for k in keys):
            return
        groups = defaultdict(list)
        for i in range(n):
            if table.col("ABLFL")[i] == "Y":
                groups[tuple(table.col(k)[i] for k in keys)].append(i)
        bad_g = {k: v for k, v in groups.items() if len(v) > 1}
        if bad_g:
            yield "ABLFL", [i for v in bad_g.values() for i in v], [f"{'/'.join(map(str, k))}: {len(v)} baseline records" for k, v in list(bad_g.items())[:3]]

    elif kind == "d_has_baseline":
        keys = ["USUBJID", "PARAMCD"] + (["SPDEVID"] if p["device"] else [])
        if not (all(table.has(k) for k in keys) and table.has("ABLFL") and table.has(p["when"])):
            return
        has_base, has_flag, rows = set(), set(), defaultdict(list)
        for i in range(n):
            k = tuple(table.col(c)[i] for c in keys)
            rows[k].append(i)
            if populated(table.col(p["when"])[i]):
                has_base.add(k)
            if table.col("ABLFL")[i] == "Y":
                has_flag.add(k)
        bad_k = sorted(has_base - has_flag, key=str)
        if bad_k:
            yield "ABLFL", [i for k in bad_k for i in rows[k]], [f"{'/'.join(map(str, k))}: {p['when']} set but no ABLFL = Y record" for k in bad_k[:3]]

    elif kind == "d_arith":
        target, a, b = p["target"], p["a"], p["b"]
        if not all(table.has(x) for x in (target, a, b)):
            return
        formula = {"diff": f"{a} - {b}", "pct": f"({a} - {b}) / {b} * 100", "ratio": f"{a} / {b}"}[p["op"]]
        bad = []
        for i in range(n):
            t, x, y = table.col(target)[i], table.col(a)[i], table.col(b)[i]
            if not all(isinstance(v, float) for v in (t, x, y)) or (p["op"] != "diff" and y == 0):
                continue
            expected = x - y if p["op"] == "diff" else (x - y) / y * 100 if p["op"] == "pct" else x / y
            if not _equalish(t, expected):
                bad.append((i, expected))
        if bad:
            yield target, [i for i, _ in bad], [f"{_subj(table, i)}: {target} {_fmt(table.col(target)[i])}, {formula} = {e:.6g}" for i, e in bad[:3]]

    elif kind == "d_value":
        for v, _ in matches(p["pat"], table.columns) if has_placeholder(p["pat"]) else [(p["pat"], {})]:
            if not table.has(v):
                continue
            col = table.col(v)
            if p["test"] == "zero":
                bad = [i for i in range(n) if col[i] == 0.0]
            else:
                bad = [i for i in range(n) if isinstance(col[i], float) and (col[i] < 0 or not col[i].is_integer())]
            if bad:
                yield v, bad, [f"{_subj(table, i)}: {v} = {_fmt(col[i])}" for i in bad[:3]]

    elif kind == "d_unique":
        v, also = p["var"], p.get("also")
        if p.get("dataset") and table.name != p["dataset"]:
            return
        if table.has(v) and (not also or table.has(also)):
            pos = defaultdict(list)
            for i, x in enumerate(table.col(v)):
                pos[(x, table.col(also)[i]) if also else x].append(i)
            d = {k: r for k, r in pos.items() if len(r) > 1}
            if d:
                yield v, [i for r in d.values() for i in r], [f"{k}: {len(r)} records" for k, r in list(d.items())[:3]]

    elif kind == "d_pair_value":
        for src in [c for c in table.columns if c.endswith(p["source"])]:
            tgt = src[: -len(p["source"])] + p["target"]
            if not table.has(tgt):
                continue
            want = None if p["expect"] == "null" else float(p["expect"])
            cond_val = None if p["when"] == "null" else p["when"]
            bad = [i for i in range(n) if (table.col(src)[i] if populated(table.col(src)[i]) else None) == cond_val
                   and table.col(tgt)[i] != want]
            if bad:
                yield tgt, bad, [f"{_subj(table, i)}: {src} {table.col(src)[i]} but {tgt} {_fmt(table.col(tgt)[i])}" for i in bad[:3]]

    elif kind == "d_implies":
        for caps in _bindings(table, [p["if_var"]]):
            iv = instantiate(p["if_var"], caps)
            tv = instantiate(p["target"], caps)
            if not (table.has(iv) and table.has(tv)):
                continue
            bad = [i for i in range(n) if table.col(iv)[i] == p["if_value"] and table.col(tv)[i] != p["value"]]
            if bad:
                yield tv, bad, [f"{_subj(table, i)}: {iv} = {p['if_value']} but {tv} = {table.col(tv)[i]}" for i in bad[:3]]

    elif kind == "d_allowed":
        for caps in _bindings(table, [p["pat"]] + p["when"]):
            v = instantiate(p["pat"], caps)
            need = [instantiate(w, caps) for w in p["when"]]
            if not table.has(v) or any(not table.has(w) for w in need):
                continue
            ok = set(p["values"])
            bad = [i for i in range(n) if all(populated(table.col(w)[i]) for w in need)
                   and populated(table.col(v)[i]) and _fmt(table.col(v)[i]) not in ok]
            if bad:
                yield v, bad, [f"{_subj(table, i)}: {v} = {_fmt(table.col(v)[i])}" for i in bad[:3]]

    elif kind == "d_max_of":
        v = p["var"]
        cols = [c for c, _ in matches(p["pat"], table.columns)]
        if not table.has(v) or not cols:
            return
        bad = []
        for i in range(n):
            vals = [table.col(c)[i] for c in cols if isinstance(table.col(c)[i], float)]
            if vals and isinstance(table.col(v)[i], float) and table.col(v)[i] != max(vals):
                bad.append(i)
        if bad:
            yield v, bad, [f"{_subj(table, i)}: {v} {_fmt(table.col(v)[i])}, latest {p['pat']} {_fmt(max(table.col(c)[i] for c in cols if isinstance(table.col(c)[i], float)))}" for i in bad[:3]]

    elif kind == "d_any_of":
        if table.has(p["unless"]) or not table.has(p["a"]):
            return
        adsl = tables.get("ADSL")
        src = table if any(True for _ in matches(p["pat"], table.columns)) else adsl
        if src is None:
            return
        cols = [c for c, _ in matches(p["pat"], src.columns)]
        if not cols:
            return
        idx = {u: j for j, u in enumerate(src.col("USUBJID"))} if src is not table and src.has("USUBJID") else None
        bad = []
        for i in range(n):
            a = table.col(p["a"])[i]
            if not populated(a):
                continue
            j = i if idx is None else idx.get(table.col("USUBJID")[i]) if table.has("USUBJID") else None
            if j is None:
                continue
            if a not in {src.col(c)[j] for c in cols}:
                bad.append(i)
        if bad:
            yield p["a"], bad, [f"{_subj(table, i)}: {p['a']} {_fmt(table.col(p['a'])[i])} matches no {p['pat']}" for i in bad[:3]]

    elif kind == "d_present_if_value":
        if table.has(p["var"]) and not table.has(p["target"]) and p["value"] in table.col(p["var"]):
            yield p["target"], [i for i, v in enumerate(table.col(p["var"])) if v == p["value"]], \
                [f"{p['var']} = {p['value']} on some records but {p['target']} is not in the dataset"]

    elif kind == "d_present_if_sdtm":
        dom = (sdtm or {}).get(p["domain"])
        if dom is not None and dom.has(p["var"]) and any(populated(v) for v in dom.col(p["var"])) and not table.has(p["target"]):
            yield p["target"], [], [f"SDTM {p['domain']}.{p['var']} has values but {table.name} has no {p['target']}"]

    elif kind == "d_period_vars":
        adsl = tables.get("ADSL")
        if adsl is None or table.name == "ADSL" or not (table.has("APERIOD") and table.has("ASPER")):
            return
        have = {(c[1:3], c[4:]) for c in adsl.columns if re.fullmatch(r"P\d{2}S\d{1,2}", c)}
        missing = set()
        for i in range(n):
            ap, sp = table.col("APERIOD")[i], table.col("ASPER")[i]
            if not (isinstance(ap, float) and isinstance(sp, float)):
                continue
            xx, w = f"{int(ap):02d}", str(int(sp))
            ok = ((xx, w) in have if p["mode"] == "both" else any(h[0] == xx for h in have) if p["mode"] == "xx"
                  else any(h[1] == w for h in have))
            if not ok:
                missing.add((xx, w))
        if missing:
            yield "ASPER", [], [f"APERIOD {xx}, ASPER {w}: ADSL has no P{xx}S{w}" for xx, w in sorted(missing)[:3]]

    elif kind == "d_seq_trace":
        if not sdtm or not table.has("USUBJID"):
            return
        for v in [c for c in table.columns if re.fullmatch(r"[A-Z]{2}SEQ", c)]:
            dom = sdtm.get(v[:2])
            if dom is None or not (dom.has(v) and dom.has("USUBJID")):
                continue
            known = set(zip(dom.col("USUBJID"), dom.col(v)))
            bad = [i for i in range(n) if populated(table.col(v)[i]) and (table.col("USUBJID")[i], table.col(v)[i]) not in known]
            if bad:
                yield v, bad, [f"{_subj(table, i)}: {v} {_fmt(table.col(v)[i])} is not in SDTM {v[:2]}" for i in bad[:3]]

    elif kind == "d_sdtm_copy":
        if not sdtm or not table.has("USUBJID"):
            return
        for seq in [c for c in table.columns if re.fullmatch(r"[A-Z]{2}SEQ", c)]:
            dom = sdtm.get(seq[:2])
            if dom is None or not (dom.has(seq) and dom.has("USUBJID")):
                continue
            pos = {(u, q): j for j, (u, q) in enumerate(zip(dom.col("USUBJID"), dom.col(seq)))}
            shared = [c for c in table.columns if dom.has(c) and c not in ("USUBJID", "STUDYID", seq, "DOMAIN")]
            for c in shared:
                bad = []
                for i in range(n):
                    j = pos.get((table.col("USUBJID")[i], table.col(seq)[i]))
                    if j is not None and populated(table.col(c)[i]) and table.col(c)[i] != dom.col(c)[j]:
                        bad.append((i, j))
                if bad:
                    yield c, [i for i, _ in bad], [f"{_subj(table, i)}: {c} {_fmt(table.col(c)[i])!r} vs SDTM {_fmt(dom.col(c)[j])!r}" for i, j in bad[:3]]

    elif kind == "d_adsl_copy":
        adsl = tables.get("ADSL")
        if adsl is None or table.name == "ADSL" or not (table.has("USUBJID") and adsl.has("USUBJID")):
            return
        pos = {u: j for j, u in enumerate(adsl.col("USUBJID"))}
        for c in [c for c in table.columns if adsl.has(c) and c not in ("USUBJID", "STUDYID")]:
            bad = [i for i in range(n) if table.col("USUBJID")[i] in pos and table.col(c)[i] != adsl.col(c)[pos[table.col("USUBJID")[i]]]]
            if bad:
                yield c, bad, [f"{_subj(table, i)}: {c} {_fmt(table.col(c)[i])!r} vs ADSL {_fmt(adsl.col(c)[pos[table.col('USUBJID')[i]]])!r}" for i in bad[:3]]

    elif kind == "d_in_adsl":
        adsl = tables.get("ADSL")
        if adsl is None or table.name == "ADSL" or not (table.has("USUBJID") and adsl.has("USUBJID")):
            return
        known = set(adsl.col("USUBJID"))
        bad = [i for i, u in enumerate(table.col("USUBJID")) if u not in known]
        if bad:
            yield "USUBJID", bad, sorted({str(table.col("USUBJID")[i]) for i in bad})[:3]

    elif kind == "d_join_equal":
        if sdtm is None or table.name != p["left"] or p["right"] not in sdtm:
            return
        right = sdtm[p["right"]]
        if not all([table.has(p["lvar"]), table.has(p["lkey"]), right.has(p["rvar"]), right.has(p["rkey"])]):
            return
        lookup = {k: v for k, v in zip(right.col(p["rkey"]), right.col(p["rvar"]))}
        bad = [i for i in range(n) if table.col(p["lkey"])[i] in lookup and table.col(p["lvar"])[i] != lookup[table.col(p["lkey"])[i]]]
        if bad:
            yield p["lvar"], bad, [f"{_subj(table, i)}: {p['lvar']} {_fmt(table.col(p['lvar'])[i])} vs {p['right']}.{p['rvar']} "
                                   f"{_fmt(lookup[table.col(p['lkey'])[i]])}" for i in bad[:3]]

    elif kind == "d_in_dm":
        if sdtm is None or "DM" not in sdtm or not table.has("USUBJID"):
            return
        known = set(zip(sdtm["DM"].col("STUDYID"), sdtm["DM"].col("USUBJID"))) if sdtm["DM"].has("STUDYID") else None
        if known is None:
            return
        bad = [i for i in range(n) if (table.col("STUDYID")[i] if table.has("STUDYID") else None, table.col("USUBJID")[i]) not in known]
        if bad:
            yield "USUBJID", bad, sorted({str(table.col("USUBJID")[i]) for i in bad})[:3]

    elif kind == "d_index_lookup":
        by = p["by"]
        if not table.has(by) or not table.has(p["a"]):
            return
        adsl = tables.get("ADSL")
        adsl_idx = {u: j for j, u in enumerate(adsl.col("USUBJID"))} if adsl is not None and adsl.has("USUBJID") else {}
        bad = []
        for i in range(n):
            k = table.col(by)[i]
            if not isinstance(k, float) or not populated(table.col(p["a"])[i]):
                continue
            idx = f"{int(k):02d}" if p["index"] == "xx" else str(int(k))
            caps = {p["index"]: idx}
            if p.get("by2"):
                k2 = table.col(p["by2"])[i] if table.has(p["by2"]) else None
                if not isinstance(k2, float):
                    continue
                caps[p["index2"]] = str(int(k2))
            target = instantiate(p["b"], caps)
            if table.has(target):
                expected = table.col(target)[i]
            elif adsl is not None and adsl.has(target) and table.has("USUBJID") and table.col("USUBJID")[i] in adsl_idx:
                expected = adsl.col(target)[adsl_idx[table.col("USUBJID")[i]]]
            else:
                continue
            if expected != table.col(p["a"])[i]:
                bad.append((i, target, expected))
        if bad:
            yield p["a"], [i for i, *_ in bad], [f"{_subj(table, i)}: {p['a']} {_fmt(table.col(p['a'])[i])} vs {t} {_fmt(e)}" for i, t, e in bad[:3]]

    elif kind == "d_index_exists":
        adsl = tables.get("ADSL")
        if adsl is None or not table.has(p["by"]):
            return
        missing = sorted({int(v) for v in table.col(p["by"]) if isinstance(v, float) and v >= p["min"]
                          and not adsl.has(instantiate(p["pat"], {"xx": f"{int(v):02d}"}))})
        if missing:
            rows = [i for i, v in enumerate(table.col(p["by"])) if isinstance(v, float) and int(v) in missing]
            yield p["by"], rows, [f"{p['by']} = {m} but ADSL has no {instantiate(p['pat'], {'xx': f'{m:02d}'})}" for m in missing[:3]]

    elif kind == "d_in_adsl_set":
        adsl = tables.get("ADSL")
        v = p["var"]
        if adsl is None or not table.has(v) or not table.has("USUBJID") or not adsl.has("USUBJID"):
            return
        cols = [c for c, _ in matches(p["pat"], adsl.columns)]
        if not cols:
            return
        per = {adsl.col("USUBJID")[j]: {adsl.col(c)[j] for c in cols} for j in range(adsl.nrows)}
        bad = [i for i in range(n) if populated(table.col(v)[i]) and table.col("USUBJID")[i] in per
               and table.col(v)[i] not in per[table.col("USUBJID")[i]]]
        if bad:
            yield v, bad, [f"{_subj(table, i)}: {v} {table.col(v)[i]!r} is not one of the subject's {p['pat']} values" for i in bad[:3]]

    elif kind == "d_all_or_none":
        v = p["var"]
        if not table.has(v) or any(not table.has(g) for g in p["group"]):
            return
        state = defaultdict(set)
        rows = defaultdict(list)
        for i in range(n):
            k = tuple(table.col(g)[i] for g in p["group"])
            state[k].add(populated(table.col(v)[i]))
            rows[k].append(i)
        bad_k = [k for k, s in state.items() if len(s) > 1]
        if bad_k:
            yield v, [i for k in bad_k for i in rows[k]], [f"{'/'.join(map(str, k)) or '(dataset)'}: {v} set on some records only" for k in bad_k[:3]]
