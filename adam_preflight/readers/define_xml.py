"""Read an ADaM (or SDTM) define.xml, Define-XML v2.0 or v2.1, into the spec model."""
from __future__ import annotations

import xml.etree.ElementTree as ET

from ..ig import infer_subclass, norm_class, norm_ig_version, norm_subclass
from ..model import Codelist, Dataset, SourceVariable, Spec, ValueLevel, Variable, WhereCondition

ODM = "http://www.cdisc.org/ns/odm/v1.3"
XLINK = "http://www.w3.org/1999/xlink"


def _ns(root) -> dict[str, str]:
    """Define 2.0 and 2.1 use different 'def' namespaces; find whichever is used."""
    def_ns = "http://www.cdisc.org/ns/def/v2.1"
    for el in root.iter():
        tag = el.tag
        if tag.startswith("{http://www.cdisc.org/ns/def/"):
            def_ns = tag[1:].split("}")[0]
            break
        for attr in el.attrib:
            if attr.startswith("{http://www.cdisc.org/ns/def/"):
                def_ns = attr[1:].split("}")[0]
                break
        else:
            continue
        break
    return {"odm": ODM, "def": def_ns, "xlink": XLINK}


def _text(el, ns) -> str:
    """Text of a Description/TranslatedText child, or ''."""
    if el is None:
        return ""
    tt = el.find("odm:Description/odm:TranslatedText", ns)
    return (tt.text or "").strip() if tt is not None else ""


def _parse(path: str):
    tree = ET.parse(path)
    root = tree.getroot()
    ns = _ns(root)
    mdv = root.find("odm:Study/odm:MetaDataVersion", ns)
    if mdv is None:
        raise ValueError(f"{path}: no Study/MetaDataVersion element; is this a define.xml?")
    return root, ns, mdv


def _ig_version(mdv, ns) -> tuple[str, str]:
    """(standard name, ADaMIG version) from v2.0 attributes or v2.1 def:Standards."""
    d = "{%s}" % ns["def"]
    name = mdv.get(d + "StandardName") or ""
    version = mdv.get(d + "StandardVersion") or ""
    if not name:
        for std in mdv.findall("def:Standards/def:Standard", ns):
            if std.get("Type") == "IG":
                name, version = std.get("Name", ""), std.get("Version", "")
                break
    return name, version


def read_define(path: str) -> Spec:
    root, ns, mdv = _parse(path)
    d = "{%s}" % ns["def"]
    std_name, std_version = _ig_version(mdv, ns)
    spec = Spec(source=path, ig_version=norm_ig_version(std_version) if "ADAM" in std_name.upper() else "")
    for std in mdv.findall("def:Standards/def:Standard", ns):  # Define-XML 2.1 declares CT packages
        if std.get("Type") == "CT":
            spec.ct_versions[std.get("PublishingSet", std.get("Name", ""))] = std.get("Version", "")
    if std_name and "ADAM" not in std_name.upper():
        spec.warnings.append(f"define.xml declares standard {std_name} {std_version}, not ADaM-IG")

    methods = {m.get("OID"): _text(m, ns) for m in mdv.findall("odm:MethodDef", ns)}
    spec.methods = methods
    comments = {c.get("OID"): _text(c, ns) for c in mdv.findall("def:CommentDef", ns)}

    # Codelists
    for cl in mdv.findall("odm:CodeList", ns):
        c = Codelist(id=cl.get("OID", ""), name=cl.get("Name", ""), data_type=cl.get("DataType", ""),
                     row=f"CodeList {cl.get('OID', '')}")
        alias = cl.find("odm:Alias[@Context='nci:ExtCodeID']", ns)
        if alias is not None:
            c.nci_code = alias.get("Name", "")
        for item in cl.findall("odm:CodeListItem", ns) + cl.findall("odm:EnumeratedItem", ns):
            ta = item.find("odm:Alias[@Context='nci:ExtCodeID']", ns)
            if ta is not None:
                c.term_codes[item.get("CodedValue", "")] = ta.get("Name", "")
        for item in cl.findall("odm:CodeListItem", ns):
            term = item.get("CodedValue", "")
            c.terms.append(term)
            dec = item.find("odm:Decode/odm:TranslatedText", ns)
            if dec is not None and dec.text:
                c.decodes[term] = dec.text.strip()
        for item in cl.findall("odm:EnumeratedItem", ns):
            c.terms.append(item.get("CodedValue", ""))
        ext = cl.find("odm:ExternalCodeList", ns)
        if ext is not None:
            c.external = ext.get("Dictionary", "external")
        spec.codelists[c.id] = c

    # ItemDefs, resolved per dataset through ItemRefs
    items = {it.get("OID"): it for it in mdv.findall("odm:ItemDef", ns)}

    def origin_of(it):
        org = it.find("def:Origin", ns)
        if org is None:
            return "", ""
        return org.get("Type", ""), _text(org, ns)

    def base_attrs(it):
        typ, pred = origin_of(it)
        clref = it.find("odm:CodeListRef", ns)
        length = it.get("Length")
        return dict(
            data_type=it.get("DataType", ""),
            length=int(length) if length and length.isdigit() else None,
            format=it.get(d + "DisplayFormat", "") or "",
            codelist=clref.get("CodeListOID", "") if clref is not None else "",
            origin=typ,
            predecessor=pred if typ.lower() == "predecessor" else "",
            comment=comments.get(it.get(d + "CommentOID"), ""),
        )

    item_of = {}  # (dataset, variable) -> its ItemDef element
    for ig in mdv.findall("odm:ItemGroupDef", ns):
        name = (ig.get("Name") or "").upper()
        raw_class = ig.get(d + "Class") or ""
        sub_raw = ""
        cls_el = ig.find("def:Class", ns)  # Define 2.1 makes Class an element with SubClass children
        if cls_el is not None:
            raw_class = cls_el.get("Name", raw_class)
            sc = cls_el.find("def:SubClass", ns)
            if sc is not None:
                sub_raw = sc.get("Name", "")
        ds = Dataset(
            name=name,
            label=_text(ig, ns),
            raw_class=raw_class,
            adam_class=norm_class(raw_class),
            structure=ig.get(d + "Structure", ""),
            comment=comments.get(ig.get(d + "CommentOID"), ""),
            row=f"ItemGroupDef {name}",
        )
        keyed = []
        for ref in ig.findall("odm:ItemRef", ns):
            it = items.get(ref.get("ItemOID"))
            if it is None:
                spec.warnings.append(f"{name}: ItemRef {ref.get('ItemOID')} has no ItemDef")
                continue
            vname = (it.get("Name") or "").upper()
            mid = ref.get("MethodOID", "")
            order = ref.get("OrderNumber")
            var = Variable(
                dataset=name, name=vname, label=_text(it, ns),
                method=methods.get(mid, ""), method_id=mid,
                mandatory=ref.get("Mandatory", ""),
                order=int(order) if order and order.isdigit() else None,
                row=f"ItemDef {it.get('OID')}", **base_attrs(it),
            )
            ds.variables[vname] = var
            item_of[(name, vname)] = it
            ks = ref.get("KeySequence")
            if ks and ks.isdigit():
                keyed.append((int(ks), vname))
        ds.keys = [v for _, v in sorted(keyed)]
        ds.subclass = norm_subclass(sub_raw) or infer_subclass(name, ds.adam_class, set(ds.variables))
        spec.datasets[name] = ds

    # Value-level metadata
    where_defs = {}
    for wc in mdv.findall("def:WhereClauseDef", ns):
        conds = []
        for rc in wc.findall("odm:RangeCheck", ns):
            target = items.get(rc.get(d + "ItemOID"))
            conds.append(WhereCondition(
                variable=(target.get("Name") if target is not None else rc.get(d + "ItemOID", "")).upper(),
                comparator=rc.get("Comparator", ""),
                values=[(cv.text or "").strip() for cv in rc.findall("odm:CheckValue", ns)],
            ))
        where_defs[wc.get("OID")] = conds
    owner = {}  # ValueListOID -> (dataset, variable)
    for (dsname, vname), it in item_of.items():
        vl = it.find("def:ValueListRef", ns)
        if vl is not None:
            owner[vl.get("ValueListOID")] = (dsname, vname)
    for vl in mdv.findall("def:ValueListDef", ns):
        dsname, vname = owner.get(vl.get("OID"), ("", ""))
        for ref in vl.findall("odm:ItemRef", ns):
            it = items.get(ref.get("ItemOID"))
            if it is None:
                continue
            wref = ref.find("def:WhereClauseRef", ns)
            conds = where_defs.get(wref.get("WhereClauseOID"), []) if wref is not None else []
            a = base_attrs(it)
            spec.value_level.append(ValueLevel(
                dataset=dsname, variable=vname, where=conds,
                where_text=" and ".join(f"{c.variable} {c.comparator} {','.join(c.values)}" for c in conds),
                data_type=a["data_type"], length=a["length"], format=a["format"], codelist=a["codelist"],
                origin=a["origin"], method=methods.get(ref.get("MethodOID", ""), ""), comment=a["comment"],
                row=f"ItemDef {it.get('OID')}",
            ))
    return spec


def read_sdtm_labels(path: str) -> dict[str, str]:
    root, ns, mdv = _parse(path)
    return {(ig.get("Name") or "").upper(): _text(ig, ns) for ig in mdv.findall("odm:ItemGroupDef", ns)}


def read_sdtm_metadata(path: str) -> dict[str, dict[str, SourceVariable]]:
    """Variables of an SDTM define.xml, by domain, for ADaM-to-SDTM rules."""
    root, ns, mdv = _parse(path)
    items = {it.get("OID"): it for it in mdv.findall("odm:ItemDef", ns)}
    out: dict[str, dict[str, SourceVariable]] = {}
    for ig in mdv.findall("odm:ItemGroupDef", ns):
        dom = (ig.get("Name") or "").upper()
        vars_ = out.setdefault(dom, {})
        for ref in ig.findall("odm:ItemRef", ns):
            it = items.get(ref.get("ItemOID"))
            if it is not None:
                n = (it.get("Name") or "").upper()
                vars_[n] = SourceVariable(dom, n, _text(it, ns), it.get("DataType", ""))
    return out
