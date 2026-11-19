"""The spec model every reader produces and every check consumes.

Specs arrive as define.xml or as Excel in many sponsor templates; readers turn
each of them into this one shape so the checks never care where a spec came from.
"""
from __future__ import annotations

from dataclasses import dataclass, field

NUMERIC_TYPES = {"integer", "float", "numeric", "num", "number", "double"}


@dataclass
class Codelist:
    id: str
    name: str = ""
    data_type: str = ""
    terms: list[str] = field(default_factory=list)
    decodes: dict[str, str] = field(default_factory=dict)
    external: str = ""  # e.g. MedDRA: a dictionary, not an enumerated list
    nci_code: str = ""  # CDISC codelist C-code the spec says this list is (C66742 ...)
    term_codes: dict[str, str] = field(default_factory=dict)  # term -> NCI term C-code, when given
    row: str = ""

    @property
    def enumerated(self) -> bool:
        return bool(self.terms) and not self.external


@dataclass
class Variable:
    dataset: str
    name: str
    label: str = ""
    data_type: str = ""
    length: int | None = None
    format: str = ""
    codelist: str = ""  # codelist id as written in the spec
    origin: str = ""
    predecessor: str = ""
    method: str = ""  # derivation text (resolved from a method id when possible)
    method_id: str = ""
    comment: str = ""
    mandatory: str = ""
    order: int | None = None
    row: str = ""  # where it sits in the source, for the report ("Variables!14")

    @property
    def is_numeric(self) -> bool:
        return self.data_type.strip().lower() in NUMERIC_TYPES

    @property
    def is_character(self) -> bool:
        return bool(self.data_type) and not self.is_numeric


@dataclass
class WhereCondition:
    variable: str
    comparator: str
    values: list[str]


@dataclass
class ValueLevel:
    dataset: str
    variable: str
    where: list[WhereCondition] = field(default_factory=list)
    where_text: str = ""
    data_type: str = ""
    length: int | None = None
    format: str = ""
    codelist: str = ""
    origin: str = ""
    method: str = ""
    comment: str = ""
    row: str = ""


@dataclass
class Dataset:
    name: str
    label: str = ""
    adam_class: str = ""  # normalised: ADSL, BDS, OCCDS, OTHER, or "" when unknown
    subclass: str = ""  # normalised: AE, TTE, NCA, POPPK, or ""
    raw_class: str = ""
    structure: str = ""
    keys: list[str] = field(default_factory=list)
    comment: str = ""
    variables: dict[str, Variable] = field(default_factory=dict)
    row: str = ""

    def has(self, name: str) -> bool:
        return name.upper() in self.variables


@dataclass
class SourceVariable:
    """A variable from the SDTM metadata (an SDTM define.xml or spec)."""
    domain: str
    name: str
    label: str = ""
    data_type: str = ""


@dataclass
class Spec:
    source: str
    ig_version: str = ""  # "1.0" .. "1.3"; empty when the spec does not say
    datasets: dict[str, Dataset] = field(default_factory=dict)
    codelists: dict[str, Codelist] = field(default_factory=dict)
    value_level: list[ValueLevel] = field(default_factory=list)
    methods: dict[str, str] = field(default_factory=dict)  # method id -> description
    ct_versions: dict[str, str] = field(default_factory=dict)  # publishing set (SDTM, ADaM...) -> date declared
    sdtm: dict[str, dict[str, SourceVariable]] | None = None  # domain -> name -> var
    sdtm_labels: dict[str, str] = field(default_factory=dict)  # SDTM domain -> dataset label
    warnings: list[str] = field(default_factory=list)  # reader problems worth reporting

    def all_variables(self):
        for ds in self.datasets.values():
            yield from ds.variables.values()

    def codelist_for(self, var: Variable) -> Codelist | None:
        return self.codelists.get(var.codelist) if var.codelist else None

    def value_level_for(self, dataset: str, variable: str) -> list[ValueLevel]:
        return [v for v in self.value_level if v.dataset == dataset and v.variable == variable]

    def allowed_values(self, var: Variable) -> tuple[set[str], bool] | None:
        """Every value the spec allows for a variable, from its codelist plus any
        value-level codelists. Returns (values, complete); complete is False when
        some value-level row has no enumerated codelist, so the set may be partial.
        None when the spec gives no enumerated values at all."""
        values: set[str] = set()
        cl = self.codelist_for(var)
        variable_level = bool(cl and cl.enumerated)
        if variable_level:
            values.update(cl.terms)
        uncovered = 0  # value-level rows that do not enumerate their values
        for v in self.value_level_for(var.dataset, var.name):
            vcl = self.codelists.get(v.codelist) if v.codelist else None
            if vcl and vcl.enumerated:
                values.update(vcl.terms)
            else:
                uncovered += 1
        if not values:
            return None
        return values, variable_level or uncovered == 0
