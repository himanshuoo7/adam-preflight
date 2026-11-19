"""Define-XML checks: schema validation plus CDISC's Define-XML conformance rules.

DEF-<n> ids are the rule identifiers of CDISC's "Conformance Rules for Define-XML
v2.1" (they cover v2.0 too; each rule states which versions it applies to). The
135 rules CDISC classes as Schema rules are enforced by validating against the
official XSDs, which come in CDISC's Define-XML release packages; the tool finds them
in a folder the user points at once (adam-preflight define-schemas <folder>). The
Specification rules that a define.xml can be checked for on its own are implemented
below, each with its official id.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .engine import Finding, Result  # noqa: E402

SOURCE = "CDISC Define-XML v2.1 Conformance Rules"
ODM = "http://www.cdisc.org/ns/odm/v1.3"
XLINK = "http://www.w3.org/1999/xlink"
ARM = "http://www.cdisc.org/ns/arm/v1.0"


def find_schemas(folder: str) -> dict[str, str]:
    """Locate the Define-XML entry schemas in CDISC release packages under a folder:
    define2-0-0.xsd, define2-1-0.xsd and the ARM-aware arm1-0-0.xsd for each version."""
    found: dict[str, str] = {}
    for root, _, files in os.walk(folder):
        for f in files:
            p = os.path.join(root, f)
            if f == "define2-0-0.xsd":
                found.setdefault("2.0", p)
            elif f == "define2-1-0.xsd":
                found.setdefault("2.1", p)
            elif f == "arm1-0-0.xsd":
                pkg = Path(root).parent  # .../schema
                text = " ".join(x.read_text(errors="ignore") for x in Path(root).glob("*.xsd"))
                ver = "2.1" if "def/v2.1" in text or (pkg / "cdisc-define-2.1").exists() else "2.0"
                found.setdefault(f"{ver}+arm", p)
    return found


def save_schemas(found: dict[str, str]) -> None:
    from . import config
    config.save({"define_schemas": found})


def saved_schemas() -> dict[str, str]:
    from . import config
    return config.load().get("define_schemas", {})


def _f(rule, sev, msg, line=None, ds="", var="", source=SOURCE):
    return Finding(rule=rule, source=source, severity=sev, dataset=ds, variable=var, message=msg,
                   location=f"line {line}" if line else "", cited=source if rule.startswith("DEF") else "")


def run_define_checks(path: str, result: Result, ct=None) -> None:
    from lxml import etree
    doc = etree.parse(path)
    root = doc.getroot()
    def_ns = next((v for v in root.nsmap.values() if v and v.startswith("http://www.cdisc.org/ns/def/")), "")
    version = "2.1" if def_ns.endswith("v2.1") else "2.0" if def_ns.endswith("v2.0") else ""
    result.define_version = version
    _schema(doc, version, root, result)
    if not version:
        result.findings.append(_f("DEF-2", "Error", "no Define-XML (def:) namespace found"))
        return
    ns = {"o": ODM, "def": def_ns, "xlink": XLINK}
    _spec_rules(doc, ns, version, result, ct, Path(path).parent)


def _schema(doc, version, root, result: Result) -> None:
    from lxml import etree
    schemas = saved_schemas()
    key = f"{version}+arm" if ARM in root.nsmap.values() and f"{version}+arm" in schemas else version
    xsd = schemas.get(key)
    if not xsd:
        result.findings.append(_f("DEF-SCHEMA", "Warning",
                                  f"Define-XML {version or '?'} schema not set up, so the 135 schema rules did not run: "
                                  "run 'adam-preflight define-schemas <folder with CDISC Define-XML packages>'",
                                  source="Built-in"))
        return
    schema = etree.XMLSchema(etree.parse(xsd))
    if schema.validate(doc):
        result.schema_valid = True
        return
    seen = 0
    for e in schema.error_log:
        seen += 1
        if seen > 200:
            result.findings.append(_f("DEF-SCHEMA", "Error", "more than 200 schema errors; only the first 200 are listed"))
            break
        msg = re.sub(r"\{http://www\.cdisc\.org/ns/(odm/v1\.3|def/v2\.[01])\}", "", e.message)
        result.findings.append(_f("DEF-SCHEMA", "Error", f"schema: {msg}", e.line))


def _text(el, ns) -> str:
    t = el.find("o:Description/o:TranslatedText", ns)
    return " ".join((t.text or "").split()) if t is not None else ""


def _ig_labels(ig: str) -> dict[str, str]:
    """Standard labels of non-indexed ADaM variables (ADSL and BDS) for DEF-266."""
    from .model import Dataset
    from .patterns import has_placeholder
    from .standards import standard_variables
    out = {}
    for cls in ("ADSL", "BDS", "OCCDS"):
        for n, m in standard_variables(ig or "1.3", Dataset(name="X", adam_class=cls)).items():
            if not has_placeholder(n):
                out.setdefault(n, m.get("label", ""))
    return out


# How the 225 Define-XML conformance rules are covered.
SCHEMA_RULES = 135
SDTM_ONLY = {"55", "67", "95", "96", "105", "239", "251"}
NEEDS_DATA = {"76"}
VIA_CT = {"179", "192"}  # CodedValue must match CDISC CT: the CT01-CT04 checks


# PMDA Define-XML rules with no CDISC Define-XML counterpart (severities as PMDA rates them, v6.0).
PMDA_SOURCE = "PMDA Define-XML Rules"
_PMDA_SEV = {"DD0067": "Warning", "DD0078": "Warning", "DD0079": "Warning", "DD0080": "Warning", "DD0081": "Warning",
             "DD0082": "Warning", "OD0030": "Error", "OD0031": "Error", "OD0032": "Error", "DD0012": "Error",
             "DD0013": "Error", "DD0014": "Error", "DD0083": "Error", "OD0041": "Error", "OD0042": "Warning",
             "DD0041": "Error", "OD0079": "Error", "OD0081": "Warning", "OD0082": "Warning", "DD0105": "Warning",
             "DD0109": "Warning", "DD0051": "Error", "DD0085": "Error"}


def _p(rule, msg, line=None, ds="", var=""):
    f = _f(rule, _PMDA_SEV[rule], msg, line, ds, var, source=PMDA_SOURCE)
    f.cited = PMDA_SOURCE
    return f


def _pmda_rules(doc, mdv, ns, oids, out) -> None:
    def dupes(tag_path, rule, what):
        seen = {}
        for e in mdv.findall(tag_path, ns):
            k = e.get("OID") or e.get("ID")
            if k in seen:
                out.append(_p(rule, f"duplicate {what} {k}", e.sourceline))
            seen[k] = e
    for path, rule, what in (("o:ItemGroupDef", "OD0030", "ItemGroupDef OID"), ("o:ItemDef", "OD0031", "ItemDef OID"),
                             ("o:CodeList", "OD0032", "CodeList OID"), ("o:MethodDef", "DD0013", "MethodDef OID"),
                             ("def:ValueListDef", "DD0014", "ValueListDef OID"), ("def:CommentDef", "DD0083", "CommentDef OID"),
                             (".//def:leaf", "DD0012", "document ID")):
        dupes(path, rule, what)

    used = {k: set() for k in ("ItemDef", "MethodDef", "CommentDef", "ValueListDef", "CodeList", "leaf")}
    for el in mdv.iter():
        for attr, kind in (("ItemOID", "ItemDef"), ("MethodOID", "MethodDef"), (f"{{{ns['def']}}}CommentOID", "CommentDef"),
                           ("ValueListOID", "ValueListDef"), ("CodeListOID", "CodeList"), ("leafID", "leaf"),
                           (f"{{{ns['def']}}}ItemOID", "ItemDef"), (f"{{{ns['def']}}}ArchiveLocationID", "leaf")):
            v = el.get(attr)
            if v:
                used[kind].add(v)
    for kind, rule, what in (("ItemDef", "DD0067", "variable"), ("leaf", "DD0078", "document"), ("CommentDef", "DD0079", "comment"),
                             ("MethodDef", "DD0080", "method"), ("ValueListDef", "DD0081", "value-level list"),
                             ("CodeList", "DD0082", "codelist")):
        for oid, el in oids[kind].items():
            if oid and oid not in used[kind]:
                out.append(_p(rule, f"{what} {oid} is defined but never referenced", el.sourceline))

    sas = {}
    usubjid_origin = {}
    for ig in oids["ItemGroupDef"].values():
        name = ig.get("Name", "")
        n = ig.get("SASDatasetName") or name
        if n in sas:
            out.append(_p("DD0051", f"SASDatasetName {n} is used by {sas[n]} and {name}", ig.sourceline, name))
        sas[n] = name
        items, orders, keys = set(), set(), set()
        for ir in ig.findall("o:ItemRef", ns):
            oid = ir.get("ItemOID")
            if oid in items:
                out.append(_p("OD0041", f"{name}: {oid} is referenced twice", ir.sourceline, name))
            items.add(oid)
            if ir.get("OrderNumber"):
                if ir.get("OrderNumber") in orders:
                    out.append(_p("OD0042", f"{name}: OrderNumber {ir.get('OrderNumber')} is used twice", ir.sourceline, name))
                orders.add(ir.get("OrderNumber"))
            if ir.get("KeySequence"):
                if ir.get("KeySequence") in keys:
                    out.append(_p("DD0041", f"{name}: KeySequence {ir.get('KeySequence')} is used twice", ir.sourceline, name))
                keys.add(ir.get("KeySequence"))
            it = oids["ItemDef"].get(oid)
            if it is None:
                continue
            org = it.find("def:Origin", ns)
            otype = org.get("Type") if org is not None else ""
            vname = it.get("Name", "")
            if re.fullmatch(r"[A-Z]*DY", vname) and vname not in ("DY",) and otype and otype not in ("Derived", "Predecessor"):
                out.append(_p("DD0105", f"{name}.{vname}: study day origin is {otype}, expected Derived", it.sourceline, name, vname))
            if vname == "USUBJID" and otype:
                usubjid_origin.setdefault(otype, []).append(name)
    if len(usubjid_origin) > 1:
        out.append(_p("DD0109", "USUBJID has different origins across datasets: " +
                      "; ".join(f"{k} in {', '.join(v)}" for k, v in usubjid_origin.items())))

    for cl in oids["CodeList"].values():
        items = cl.findall("o:CodeListItem", ns) + cl.findall("o:EnumeratedItem", ns)
        if not items and cl.find("o:ExternalCodeList", ns) is None:
            out.append(_p("OD0081", f"CodeList {cl.get('OID')} has no terms", cl.sourceline))
        vals = [i.get("CodedValue") for i in items]
        for v in sorted({v for v in vals if vals.count(v) > 1}):
            out.append(_p("OD0079", f"CodeList {cl.get('OID')}: term {v!r} appears more than once", cl.sourceline))
        cli = cl.findall("o:CodeListItem", ns)
        if cli and any(i.find("o:Decode", ns) is None for i in cli):
            out.append(_p("OD0082", f"CodeList {cl.get('OID')}: some terms have no decoded value", cl.sourceline))

    pi = [x for x in doc.getroot().itersiblings(preceding=True) if getattr(x, "target", "") == "xml-stylesheet"]
    if not pi:
        out.append(_p("DD0085", "no xml-stylesheet processing instruction: reviewers open define.xml in a browser through it"))


def implemented_rules() -> set[str]:
    return set(re.findall(r'"DEF-(\d+)"', Path(__file__).read_text()))


def etree_localname(el) -> str:
    return el.tag.split("}")[-1] if isinstance(el.tag, str) else ""


def _attr(el, ns, name):
    if ":" in name:
        p, n = name.split(":")
        return el.get(f"{{{ns[p]}}}{n}")
    return el.get(name)


def _spec_rules(doc, ns, version, result: Result, ct, base: Path) -> None:
    out = result.findings
    root = doc.getroot()
    v21 = version == "2.1"
    submission = (_attr(root, ns, "def:Context") or "").lower() == "submission"
    if etree_localname(root) != "ODM":
        out.append(_f("DEF-2", "Error", "the root element is not ODM", root.sourceline))
        return
    studies = root.findall("o:Study", ns)
    if len(studies) != 1:
        out.append(_f("DEF-10" if not studies else "DEF-11", "Error", f"{len(studies)} Study elements; exactly one is required"))
        return
    mdvs = studies[0].findall("o:MetaDataVersion", ns)
    if len(mdvs) != 1:
        out.append(_f("DEF-24" if not mdvs else "DEF-25", "Error", f"{len(mdvs)} MetaDataVersion elements; exactly one is required"))
        return
    mdv = mdvs[0]
    if not root.get("ODMVersion"):
        out.append(_f("DEF-6", "Error", "ODM/@ODMVersion is missing", root.sourceline))

    oids = {}
    for tag in ("ItemGroupDef", "ItemDef", "CodeList", "MethodDef"):
        oids[tag] = {e.get("OID"): e for e in mdv.findall(f"o:{tag}", ns)}
    for tag in ("CommentDef", "ValueListDef", "WhereClauseDef", "Standard", "leaf"):
        # def:leaf sits under MetaDataVersion (documents) and under each ItemGroupDef (dataset files)
        path = f"def:Standards/def:{tag}" if tag == "Standard" else f".//def:{tag}" if tag == "leaf" else f"def:{tag}"
        oids[tag] = {(e.get("OID") or e.get("ID")): e for e in mdv.findall(path, ns)}
    comments, standards = oids["CommentDef"], oids["Standard"]

    def ref(el, attr, target, rule, what):
        val = _attr(el, ns, attr)
        if val and val not in oids[target]:
            out.append(_f(rule, "Error", f"{what} {val} is referenced but not defined", el.sourceline))

    # --- references that must resolve
    if v21:
        ref(mdv, "def:CommentOID", "CommentDef", "DEF-30", "def:CommentDef")
    for ig in oids["ItemGroupDef"].values():
        name = ig.get("Name", "")
        ref(ig, "def:CommentOID", "CommentDef", "DEF-127", "def:CommentDef")
        for ir in ig.findall("o:ItemRef", ns):
            ref(ir, "ItemOID", "ItemDef", "DEF-65", "ItemDef")
            ref(ir, "MethodOID", "MethodDef", "DEF-74", "MethodDef")
            if ir.find("def:WhereClauseRef", ns) is not None:
                out.append(_f("DEF-79", "Error", f"{name}: def:WhereClauseRef is only allowed in value-level ItemRefs", ir.sourceline, name))
        # --- dataset attributes
        sas = ig.get("SASDatasetName")
        if sas is None and v21 and submission:
            out.append(_f("DEF-108", "Error", f"{name}: SASDatasetName is missing", ig.sourceline, name))
        if sas is not None:
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,7}", sas):
                out.append(_f("DEF-109", "Error", f"{name}: SASDatasetName {sas!r} is not a valid SAS dataset name", ig.sourceline, name))
            if sas.upper() != name.upper():
                out.append(_f("DEF-110", "Error", f"{name}: SASDatasetName {sas!r} differs from Name", ig.sourceline, name))
        loc = _attr(ig, ns, "def:ArchiveLocationID")
        if loc:
            leaf = oids["leaf"].get(loc)
            if leaf is None:
                out.append(_f("DEF-112", "Error", f"{name}: def:ArchiveLocationID {loc} has no def:leaf", ig.sourceline, name))
            else:
                href = leaf.get(f"{{{XLINK}}}href", "")
                stem = Path(href).stem
                if sas and stem and stem.upper() != sas.upper():
                    out.append(_f("DEF-112", "Error", f"{name}: SASDatasetName {sas} does not match the dataset file {href}", ig.sourceline, name))
        elif v21 and submission and _attr(ig, ns, "def:HasNoData") != "Yes":
            out.append(_f("DEF-119", "Error", f"{name}: no def:ArchiveLocationID (and def:HasNoData is not Yes)", ig.sourceline, name))
        if v21 and submission and not loc and _attr(ig, ns, "def:HasNoData") is None:
            out.append(_f("DEF-125", "Error", f"{name}: neither def:ArchiveLocationID nor def:HasNoData is given", ig.sourceline, name))
        desc = _text(ig, ns)
        if v21 and _attr(ig, ns, "def:IsNonStandard") == "Yes" and not desc:
            out.append(_f("DEF-57", "Error", f"{name}: non-standard dataset without a Description", ig.sourceline, name))
        if v21 and name.upper() == "ADSL" and desc and desc != "Subject-Level Analysis Dataset":
            out.append(_f("DEF-265", "Warning", f'ADSL Description "{desc}" differs from the standard "Subject-Level Analysis Dataset"',
                          ig.sourceline, name))
        if v21:
            std = _attr(ig, ns, "def:StandardOID")
            nonstd = _attr(ig, ns, "def:IsNonStandard")
            if std and nonstd:
                out.append(_f("DEF-121", "Error", f"{name}: def:IsNonStandard must not be set when def:StandardOID is", ig.sourceline, name))
            if not std and not nonstd:
                out.append(_f("DEF-122", "Error", f"{name}: neither def:StandardOID nor def:IsNonStandard is given", ig.sourceline, name))
            if std:
                s = standards.get(std)
                if s is None or s.get("Type") != "IG":
                    out.append(_f("DEF-124", "Error", f"{name}: def:StandardOID {std} is not an IG def:Standard", ig.sourceline, name))
                elif s.get("Name", "").upper().startswith("ADAM"):
                    if ig.get("Domain"):
                        out.append(_f("DEF-106", "Error", f"{name}: Domain must be omitted for ADaM datasets", ig.sourceline, name))
                    if ig.get("Purpose") != "Analysis":
                        out.append(_f("DEF-252", "Error", f"{name}: Purpose is {ig.get('Purpose')!r}; ADaM datasets use 'Analysis'", ig.sourceline, name))
            if submission and ig.find("def:Class", ns) is None:
                out.append(_f("DEF-131", "Error", f"{name}: def:Class is missing", ig.sourceline, name))
            if _attr(ig, ns, "def:HasNoData") == "Yes" and not _attr(ig, ns, "def:CommentOID"):
                out.append(_f("DEF-240", "Error", f"{name}: def:HasNoData is Yes but no comment explains why", ig.sourceline, name))
        if ig.get("IsReferenceData") == "Yes" and ig.get("Repeating") != "No":
            out.append(_f("DEF-260", "Error", f"{name}: reference data must have Repeating='No'", ig.sourceline, name))
        refs = ig.findall("o:ItemRef", ns)
        if len(refs) > 1 and any(r.get("OrderNumber") is None for r in refs):
            out.append(_f("DEF-238", "Error", f"{name}: some ItemRefs have no OrderNumber", ig.sourceline, name))
        if v21 and submission and not any(r.get("KeySequence") for r in refs):
            out.append(_f("DEF-70", "Error", f"{name}: no ItemRef has a KeySequence", ig.sourceline, name))
        for ir in refs:
            item = oids["ItemDef"].get(ir.get("ItemOID"))
            if item is None:
                continue
            origin = item.find("def:Origin", ns)
            if origin is not None and origin.get("Type") == "Derived" and not ir.get("MethodOID"):
                f = _f("DEF-73", "Error", f"{name}.{item.get('Name')}: origin is Derived but the ItemRef has no MethodOID",
                       ir.sourceline, name, item.get("Name", ""))
                f.topic = "method"
                out.append(f)

    # --- variables
    used_vl = {}
    for vl in oids["ValueListDef"].values():
        for ir in vl.findall("o:ItemRef", ns):
            ref(ir, "ItemOID", "ItemDef", "DEF-65", "ItemDef")
            ref(ir, "MethodOID", "MethodDef", "DEF-74", "MethodDef")
            w = ir.find("def:WhereClauseRef", ns)
            if w is not None:
                ref(w, "WhereClauseOID", "WhereClauseDef", "DEF-81", "def:WhereClauseDef")
            used_vl[ir.get("ItemOID")] = vl.get("OID")
            item = oids["ItemDef"].get(ir.get("ItemOID"))
            if item is not None:
                o = item.find("def:Origin", ns)
                if o is not None and o.get("Type") == "Derived" and not ir.get("MethodOID"):
                    out.append(_f("DEF-73", "Error", f"value-level {item.get('Name')} ({ir.get('ItemOID')}) is Derived but has no MethodOID", ir.sourceline))
    acrf = {d.get("leafID") for d in mdv.findall("def:AnnotatedCRF/def:DocumentRef", ns)}
    no_data_items = {ir.get("ItemOID") for ir in mdv.iter(f"{{{ODM}}}ItemRef") if _attr(ir, ns, "def:HasNoData") == "Yes"}
    ig_labels = _ig_labels(result.ig)
    parent_len = {}
    for it in oids["ItemDef"].values():
        vref = it.find("def:ValueListRef", ns)
        if vref is not None:
            ref(vref, "ValueListOID", "ValueListDef", "DEF-163", "def:ValueListDef")
            if it.get("Length", "").isdigit():
                parent_len[vref.get("ValueListOID")] = (int(it.get("Length")), it.get("Name"))
    for it in oids["ItemDef"].values():
        n, dt, length = it.get("Name", ""), it.get("DataType", ""), it.get("Length")
        ref(it, "def:CommentOID", "CommentDef", "DEF-148", "def:CommentDef")
        cl = it.find("o:CodeListRef", ns)
        if cl is not None:
            ref(cl, "CodeListOID", "CodeList", "DEF-151", "CodeList")
        if dt in ("text", "integer", "float") and not length:
            out.append(_f("DEF-141", "Error", f"{it.get('OID')}: Length is required for {dt}", it.sourceline, var=n))
        if length and dt not in ("text", "integer", "float"):
            out.append(_f("DEF-143", "Error", f"{it.get('OID')}: Length must not be given for {dt}", it.sourceline, var=n))
        if dt == "float" and not it.get("SignificantDigits"):
            out.append(_f("DEF-145", "Error", f"{it.get('OID')}: SignificantDigits is required for float", it.sourceline, var=n))
        vlo = used_vl.get(it.get("OID"))
        if vlo in parent_len and length and length.isdigit() and int(length) > parent_len[vlo][0]:
            out.append(_f("DEF-142", "Error", f"value-level {it.get('OID')} length {length} exceeds {parent_len[vlo][1]}'s length {parent_len[vlo][0]}",
                          it.sourceline, var=n))
        origin = it.find("def:Origin", ns)
        if origin is None and it.find("def:ValueListRef", ns) is None:
            rule = "DEF-154" if v21 and submission else "DEF-155"
            if it.get("OID") not in used_vl or rule == "DEF-154":
                out.append(_f(rule, "Error", f"{it.get('OID')}: no def:Origin", it.sourceline, var=n))
        if origin is not None:
            for pr in origin.iter(f"{{{ns['def']}}}PDFPageRef"):
                if pr.get("Type") == "PhysicalRef" and not pr.get("PageRefs"):
                    if not pr.get("FirstPage"):
                        out.append(_f("DEF-48", "Error", f"{it.get('OID')}: PDFPageRef has neither PageRefs nor FirstPage", pr.sourceline, var=n))
                    if not pr.get("LastPage"):
                        out.append(_f("DEF-50", "Error", f"{it.get('OID')}: PDFPageRef has neither PageRefs nor LastPage", pr.sourceline, var=n))
            if v21 and origin.get("Type") == "Collected" and origin.get("Source") in ("Investigator", "Subject"):
                if origin.find(".//def:PDFPageRef", ns) is None:
                    out.append(_f("DEF-44", "Error", f"{it.get('OID')}: Collected from {origin.get('Source')} but no aCRF page reference",
                                  origin.sourceline, var=n))
                elif not any((d.get("leafID") in acrf) for d in origin.findall("def:DocumentRef", ns)):
                    out.append(_f("DEF-159", "Error", f"{it.get('OID')}: the page reference does not point to the annotated CRF",
                                  origin.sourceline, var=n))
        if v21 and it.get("OID") in no_data_items and not _attr(it, ns, "def:CommentOID"):
            out.append(_f("DEF-242", "Error", f"{it.get('OID')}: an ItemRef says HasNoData but no comment explains it", it.sourceline, var=n))
        if v21 and n in ig_labels and _text(it, ns) and _text(it, ns) != ig_labels[n]:
            out.append(_f("DEF-266", "Warning", f'{n}: Description "{_text(it, ns)}" differs from the IG label "{ig_labels[n]}"',
                          it.sourceline, var=n))

    # --- where clauses
    item_group = {ir.get("ItemOID"): ig.get("Name") for ig in oids["ItemGroupDef"].values() for ir in ig.findall("o:ItemRef", ns)}
    for wc in oids["WhereClauseDef"].values():
        ref(wc, "def:CommentOID", "CommentDef", "DEF-83", "def:CommentDef")
        groups = set()
        for rc in wc.findall("o:RangeCheck", ns):
            ref(rc, "def:ItemOID", "ItemDef", "DEF-91", "ItemDef")
            groups.add(item_group.get(_attr(rc, ns, "def:ItemOID")))
        if len(groups - {None}) > 1 and not _attr(wc, ns, "def:CommentOID"):
            out.append(_f("DEF-84", "Error", f"{wc.get('OID')}: refers to variables of several datasets but has no comment", wc.sourceline))

    # --- codelists
    names = {}
    for cl in oids["CodeList"].values():
        cname = cl.get("Name", "")
        if v21:
            if cname in names:
                out.append(_f("DEF-172", "Error", f"CodeList name {cname!r} is used by {names[cname]} and {cl.get('OID')}", cl.sourceline))
            names[cname] = cl.get("OID")
            ref(cl, "def:CommentOID", "CommentDef", "DEF-177", "def:CommentDef")
            has_alias = cl.find("o:Alias[@Context='nci:ExtCodeID']", ns) is not None
            std = _attr(cl, ns, "def:StandardOID")
            nonstd = _attr(cl, ns, "def:IsNonStandard")
            if nonstd is not None and nonstd != "Yes":
                out.append(_f("DEF-167", "Error", f"CodeList {cl.get('OID')}: def:IsNonStandard must be 'Yes' when present", cl.sourceline))
            if std and len(cl.findall("o:Alias[@Context='nci:ExtCodeID']", ns)) != 1:
                out.append(_f("DEF-249", "Error", f"CodeList {cl.get('OID')}: a CT codelist needs exactly one NCI Alias", cl.sourceline))
            if not has_alias and not _attr(cl, ns, "def:IsNonStandard"):
                out.append(_f("DEF-153", "Error", f"CodeList {cl.get('OID')}: no NCI Alias and no def:IsNonStandard", cl.sourceline))
            if std and (standards.get(std) is None or standards[std].get("Type") != "CT"):
                out.append(_f("DEF-152", "Error", f"CodeList {cl.get('OID')}: def:StandardOID {std} is not a CT def:Standard", cl.sourceline))
            if has_alias and submission and not std:
                out.append(_f("DEF-176", "Error", f"CodeList {cl.get('OID')} has an NCI code but no def:StandardOID", cl.sourceline))
        fmt = cl.get("SASFormatName")
        if fmt and (not re.fullmatch(r"\$?[A-Za-z_][A-Za-z0-9_]{0,31}", fmt) or (cl.get("DataType") == "text") != fmt.startswith("$")):
            out.append(_f("DEF-175", "Error", f"CodeList {cl.get('OID')}: SASFormatName {fmt!r} is not valid for {cl.get('DataType')}", cl.sourceline))
        for tag, rank_rule, order_rule in (("EnumeratedItem", "DEF-183", "DEF-185"), ("CodeListItem", "DEF-194", "DEF-196")):
            items = cl.findall(f"o:{tag}", ns)
            for attr, rule in (("Rank", rank_rule), ("OrderNumber", order_rule)):
                given = [i.get(attr) is not None for i in items]
                if any(given) and not all(given):
                    out.append(_f(rule, "Error", f"CodeList {cl.get('OID')}: {attr} is given for some {tag}s but not all", cl.sourceline))
            if ct is not None and v21:
                alias = cl.find("o:Alias[@Context='nci:ExtCodeID']", ns)
                cdisc = ct.codelists.get(alias.get("Name")) if alias is not None else None
                if cdisc is not None:
                    for i in items:
                        ext = _attr(i, ns, "def:ExtendedValue") == "Yes"
                        known = i.get("CodedValue") in cdisc.terms
                        if not cdisc.extensible and ext:
                            out.append(_f("DEF-187" if tag == "EnumeratedItem" else "DEF-202", "Error",
                                          f"CodeList {cl.get('OID')}: {i.get('CodedValue')!r} is marked ExtendedValue but {cdisc.submission} is not extensible",
                                          i.sourceline))
                        if cdisc.extensible and not known and not ext:
                            out.append(_f("DEF-186" if tag == "EnumeratedItem" else "DEF-201", "Error",
                                          f"CodeList {cl.get('OID')}: sponsor term {i.get('CodedValue')!r} needs def:ExtendedValue='Yes'",
                                          i.sourceline))

    # --- CDISC CT on standard variables: the codelist and its terms carry NCI codes
    from .ctchecks import bound_codelists
    for it in oids["ItemDef"].values():
        n = it.get("Name", "")
        bound = bound_codelists(result.ig, n, include_sdtm=False)  # the ADaM standard's own CT requirements
        if not bound or it.get("DataType") not in ("text", "integer"):
            continue
        clref = it.find("o:CodeListRef", ns)
        if clref is None:
            if v21:
                out.append(_f("DEF-149", "Error", f"{n}: the standard requires CDISC codelist {', '.join(bound)} but the ItemDef has no CodeListRef",
                              it.sourceline, var=n))
            continue
        cl = oids["CodeList"].get(clref.get("CodeListOID"))
        if cl is None:
            continue
        if cl.find("o:Alias[@Context='nci:ExtCodeID']", ns) is None:
            out.append(_f("DEF-97", "Error", f"CodeList {cl.get('OID')} (for standard variable {n}) has no NCI Alias", cl.sourceline, var=n))
            continue
        for tag, rule in (("EnumeratedItem", "DEF-98"), ("CodeListItem", "DEF-99")):
            for i in cl.findall(f"o:{tag}", ns):
                if _attr(i, ns, "def:ExtendedValue") != "Yes" and i.find("o:Alias[@Context='nci:ExtCodeID']", ns) is None:
                    out.append(_f(rule, "Error", f"CodeList {cl.get('OID')}: term {i.get('CodedValue')!r} has no NCI Alias and is not marked ExtendedValue",
                                  i.sourceline, var=n))

    _pmda_rules(doc, mdv, ns, oids, out)

    # --- methods, standards, leaves
    for m in oids["MethodDef"].values():
        if not m.get("Type"):
            out.append(_f("DEF-208", "Error", f"MethodDef {m.get('OID')}: Type is missing", m.sourceline))
        elif m.get("Type") not in ("Computation", "Imputation"):
            out.append(_f("DEF-209", "Error", f"MethodDef {m.get('OID')}: Type {m.get('Type')!r} is not Computation or Imputation", m.sourceline))
    if v21 and submission and not oids["ItemGroupDef"]:
        out.append(_f("DEF-93", "Error", "no ItemGroupDef (dataset) is defined", mdv.sourceline))
    if v21:
        stds = mdv.findall("def:Standards", ns)
        if stds and not standards:
            out.append(_f("DEF-258", "Error", "def:Standards has no def:Standard", stds[0].sourceline))
        for s_ in standards.values():
            if s_.get("Type") == "IG" and s_.get("Name", "").upper().startswith("ADAM") and \
                    s_.get("Version") not in ("1.0", "1.1", "1.2", "1.3"):
                out.append(_f("DEF-263", "Error", f"def:Standard {s_.get('OID')}: {s_.get('Name')} version {s_.get('Version')!r} does not exist",
                              s_.sourceline))
        if submission and not stds:
            out.append(_f("DEF-31", "Error", "def:Standards is missing", mdv.sourceline))
        if len(stds) > 1:
            out.append(_f("DEF-32", "Error", "more than one def:Standards", mdv.sourceline))
        for s in standards.values():
            if s.get("Type") == "CT" and not s.get("PublishingSet"):
                out.append(_f("DEF-35", "Error", f"def:Standard {s.get('OID')} is CT but has no PublishingSet", s.sourceline))
            ref(s, "def:CommentOID", "CommentDef", "DEF-256", "def:CommentDef")
    missing = []
    for leaf_id, leaf in oids["leaf"].items():
        if leaf_id and not re.fullmatch(r"[A-Za-z_][\w.\-]*", leaf_id):
            out.append(_f("DEF-259", "Error", f"def:leaf ID {leaf_id!r} is not a valid identifier", leaf.sourceline))
        href = leaf.get(f"{{{XLINK}}}href", "")
        if href and not re.match(r"^[a-z]+://", href) and not (base / href).exists():
            missing.append(href)
    if missing:  # normal before datasets exist; worth a look before submission
        out.append(_f("SPC-D01", "Notice", f"{len(missing)} files the define.xml links to are not next to it: "
                      f"{', '.join(missing[:8])}" + (" ..." if len(missing) > 8 else ""), source="Built-in"))
