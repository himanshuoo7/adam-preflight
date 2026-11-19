"""CDISC Controlled Terminology: fetch a dated package set, cache it, look terms up.

Source: the CT packages CDISC distributes with CDISC CORE (resources/cache in
github.com/cdisc-org/cdisc-rules-engine, MIT): sdtmct-, adamct- and define-xmlct-
<date>.pkl, one per quarterly CDISC release. They hold plain data only; they are
loaded with an unpickler that refuses every class and converted to JSON in
~/.adam-preflight/ct (or $ADAM_PREFLIGHT_HOME/ct). The user picks the date: CT
versions differ, and a submission declares the one it used.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pickle
import pickletools
import re
import tempfile
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

REPO = "cdisc-org/cdisc-rules-engine"
RAW = f"https://raw.githubusercontent.com/{REPO}/main/resources/cache/"
TREE = f"https://api.github.com/repos/{REPO}/git/trees/main?recursive=1"
PACKAGES = ("sdtmct", "adamct", "define-xmlct")
_UNSAFE = {"GLOBAL", "STACK_GLOBAL", "REDUCE", "INST", "OBJ", "NEWOBJ", "NEWOBJ_EX", "BUILD"}


def home() -> Path:
    return Path(os.environ.get("ADAM_PREFLIGHT_HOME", Path.home() / ".adam-preflight")) / "ct"


@dataclass
class Term:
    value: str
    code: str = ""
    preferred: str = ""
    synonyms: list[str] = field(default_factory=list)


@dataclass
class CdiscCodelist:
    code: str
    submission: str
    name: str
    extensible: bool
    package: str
    terms: dict[str, Term] = field(default_factory=dict)

    def find_alias(self, value: str) -> Term | None:
        """The term a non-standard spelling stands for ('Yes' -> Y, 'female' -> F)."""
        v = value.strip().lower()
        for t in self.terms.values():
            if v == t.value.lower() or v == t.preferred.lower() or v in (s.lower() for s in t.synonyms):
                return t
        return None


class CT:
    def __init__(self, date: str, codelists: dict[str, CdiscCodelist], packages: list[str]):
        self.date, self.codelists, self.packages = date, codelists, packages
        self.by_submission: dict[str, CdiscCodelist] = {}
        for cl in codelists.values():
            self.by_submission.setdefault(cl.submission.upper(), cl)

    @property
    def label(self) -> str:
        return f"CDISC CT {self.date}"


# ---------------------------------------------------------------- cache

def cached_versions() -> list[str]:
    d = home()
    return sorted(p.stem.removeprefix("ct-") for p in d.glob("ct-*.json")) if d.exists() else []


def load(date: str) -> CT:
    path = home() / f"ct-{date}.json"
    if not path.exists():
        near = nearest(date, cached_versions())
        if not near:
            raise FileNotFoundError(f"CT {date} is not downloaded; run: adam-preflight ct fetch {date}")
        path = home() / f"ct-{near}.json"
    raw = json.loads(path.read_text())
    cls = {}
    for code, c in raw["codelists"].items():
        cls[code] = CdiscCodelist(code=code, submission=c["submission"], name=c["name"], extensible=c["extensible"],
                                  package=c["package"],
                                  terms={v: Term(v, t["code"], t["preferred"], t["synonyms"]) for v, t in c["terms"].items()})
    return CT(raw["date"], cls, raw["packages"])


def nearest(date: str, versions: list[str], days: int = 7) -> str:
    """CDISC dates a release on its publication day; CORE's cache is sometimes a day
    off (2026-09-26 vs 2026-09-25). Accept a version within a week."""
    try:
        want = dt.date.fromisoformat(date)
    except ValueError:
        return ""
    best = None
    for v in versions:
        try:
            d = abs((dt.date.fromisoformat(v) - want).days)
        except ValueError:
            continue
        if d <= days and (best is None or d < best[0]):
            best = (d, v)
    return best[1] if best else ""


# ---------------------------------------------------------------- fetch

def remote_versions() -> list[str]:
    with urllib.request.urlopen(TREE, timeout=60) as r:
        tree = json.load(r)["tree"]
    dates = set()
    for item in tree:
        m = re.search(r"resources/cache/(sdtmct|adamct)-(\d{4}-\d{2}-\d{2})\.pkl$", item["path"])
        if m:
            dates.add(m.group(2))
    return sorted(dates)


class _DataOnly(pickle.Unpickler):
    def find_class(self, module, name):
        raise pickle.UnpicklingError(f"refusing {module}.{name}: data-only pickle expected")


def _safe_load(data: bytes):
    ops = {op.name for op, _, _ in pickletools.genops(data)}
    if ops & _UNSAFE:
        raise ValueError(f"CT package contains executable pickle opcodes {sorted(ops & _UNSAFE)}; refusing it")
    import io
    return _DataOnly(io.BytesIO(data)).load()


def fetch(date: str, log=print) -> Path:
    versions = remote_versions()
    chosen = date if date in versions else nearest(date, versions)
    if not chosen:
        raise ValueError(f"no CDISC CT release near {date}; available: {', '.join(versions[-8:])} ...")
    if chosen != date:
        log(f"using CT {chosen} (CORE's date for the {date} release)")
    out = {"date": chosen, "source": f"{REPO} resources/cache", "packages": [], "codelists": {}}
    for pkg in PACKAGES:
        url = f"{RAW}{pkg}-{chosen}.pkl"
        try:
            with urllib.request.urlopen(url, timeout=300) as r:
                data = r.read()
        except Exception:
            log(f"  {pkg}: not published for {chosen}")
            continue
        package = _safe_load(data)
        out["packages"].append(package.get("package", f"{pkg}-{chosen}"))
        for cl in package.get("codelists", []):
            entry = out["codelists"].setdefault(cl["conceptId"], {
                "submission": cl.get("submissionValue", ""), "name": cl.get("name", ""),
                "extensible": str(cl.get("extensible", "")).lower() in ("true", "yes"), "package": pkg, "terms": {}})
            for t in cl.get("terms", []):
                entry["terms"].setdefault(t.get("submissionValue", ""), {
                    "code": t.get("conceptId", ""), "preferred": t.get("preferredTerm", ""),
                    "synonyms": t.get("synonyms") or []})
        log(f"  {pkg}: {len(package.get('codelists', []))} codelists")
    if not out["codelists"]:
        raise ValueError(f"nothing downloaded for CT {chosen}")
    home().mkdir(parents=True, exist_ok=True)
    path = home() / f"ct-{chosen}.json"
    with tempfile.NamedTemporaryFile("w", dir=home(), delete=False) as tmp:
        json.dump(out, tmp, separators=(",", ":"))
    os.replace(tmp.name, path)
    return path
