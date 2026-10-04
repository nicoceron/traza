"""Declarative retained-table definitions: what one source table means.

A definition is code, reviewed and hashed into every manifest (the style of
``cpdi_geography.city_layers``). It lists every source field exactly once:

* mapped: fetched, typed and normalised into ``rows.parquet``, optionally a
  standard key (NIT, UNSPSC, DIVIPOLA) and optionally searchable;
* passthrough: fetched and kept as source text in ``raw.parquet`` only, with
  no reviewed meaning;
* excluded: never requested from the source, with the reason recorded.

Personal data is excluded, so it is never downloaded. A field the source adds
later is not in the definition and therefore never requested until a person
classifies it; schema checks report it. The source block (dataset, host,
publisher, licence) belongs to the source package and only has to be a frozen
dataclass; it is hashed together with the rest.

Nothing here performs IO. ``TableBuildRuntime`` executes a definition.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Literal, Protocol

from cpdi_contracts import ContractViolation, canonical_json_hash

ColumnType = Literal[
    "text", "integer", "number", "money", "boolean", "date", "local_timestamp", "url", "month_date"
]
DUCKDB_TYPES: dict[str, str] = {
    "text": "VARCHAR",
    "integer": "BIGINT",
    "number": "DOUBLE",
    "money": "DECIMAL(18,2)",
    "boolean": "BOOLEAN",
    "date": "DATE",
    "local_timestamp": "TIMESTAMP",
    "url": "VARCHAR",
    "month_date": "DATE",
}
NIT_FORMS = ("nit", "nit_dv", "dv_mismatch", "other_id", "missing")
DEFAULT_MISSING = ("No Definido",)
_OUTPUT = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
_SOURCE = re.compile(r"^[a-z_][a-z0-9_]{0,127}$")
_TABLE = re.compile(r"^[a-z][a-z0-9_]{0,30}\.[a-z][a-z0-9_]{0,40}$")
_RESERVED = frozenset({"row_key", "row_hash", "search_text", "source_row_id"})


def invalid(message: str) -> ContractViolation:
    return ContractViolation(message, code="TABLE_DEFINITION_INVALID")


# --- key roles -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class NitKey:
    """A Colombian tax identifier.

    ``<name>`` holds the 9-digit corporate NIT base only when the value has the
    corporate shape (``[89]`` + 8 digits) and either carries no check digit or
    carries one that verifies (DIAN algorithm). ``<name>_dv`` is the verified or
    computed check digit, ``<name>_form`` one of ``NIT_FORMS`` and
    ``<name>_digits`` the value's digits without any NIT claim. ``kind_field``
    names the source field carrying the document type; a natural-person
    document is never claimed as a NIT.
    """

    kind_field: str | None = None
    role: Literal["nit"] = "nit"


@dataclass(frozen=True, slots=True)
class UnspscKey:
    """UNSPSC product code: ``<name>`` 8 digits, plus segment/family/class prefixes."""

    role: Literal["unspsc"] = "unspsc"


@dataclass(frozen=True, slots=True)
class UnspscListKey:
    """A comma-separated list of UNSPSC codes: ``<name>`` is the sorted list of readable codes."""

    role: Literal["unspsc_list"] = "unspsc_list"


@dataclass(frozen=True, slots=True)
class DepartmentKey:
    """A department label resolved to its 2-digit DIVIPOLA code (``<name>_code``)."""

    role: Literal["divipola_department"] = "divipola_department"


@dataclass(frozen=True, slots=True)
class MunicipalityKey:
    """A municipality label resolved inside ``department`` (an output column name)."""

    department: str
    role: Literal["divipola_municipality"] = "divipola_municipality"


@dataclass(frozen=True, slots=True)
class MunicipalityCodeKey:
    """A value embedding a 5-digit municipality code (``CO-MET-50001``), validated."""

    role: Literal["divipola_municipality_code"] = "divipola_municipality_code"


Key = NitKey | UnspscKey | UnspscListKey | DepartmentKey | MunicipalityKey | MunicipalityCodeKey


# --- field uses ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Mapped:
    name: str
    type: ColumnType
    label: str
    key: Key | None = None
    required: bool = False
    search: bool = False
    # Extra source tokens meaning "not published", beyond the table's defaults.
    missing: tuple[str, ...] = ()
    # month_date only: the source field holding the year.
    year_field: str | None = None


@dataclass(frozen=True, slots=True)
class Passthrough:
    kind: Literal["passthrough"] = "passthrough"


@dataclass(frozen=True, slots=True)
class Excluded:
    reason: str


@dataclass(frozen=True, slots=True)
class SourceField:
    source: str
    source_type: str
    use: Mapped | Passthrough | Excluded


def col(
    source: str,
    source_type: str,
    name: str,
    type: ColumnType,
    label: str,
    *,
    key: Key | None = None,
    required: bool = False,
    search: bool = False,
    missing: tuple[str, ...] = (),
    year_field: str | None = None,
) -> SourceField:
    return SourceField(
        source,
        source_type,
        Mapped(name, type, label, key, required, search, missing, year_field),
    )


def keep(source: str, source_type: str) -> SourceField:
    return SourceField(source, source_type, Passthrough())


def drop(source: str, source_type: str, reason: str) -> SourceField:
    return SourceField(source, source_type, Excluded(reason))


# --- row identity and refresh ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ContentKey:
    """``row_key`` is a hash of every fetched value; identical rows get ``-2``, ``-3``…"""

    kind: Literal["content"] = "content"


@dataclass(frozen=True, slots=True)
class EntityKey:
    """``row_key`` is a mapped column; the newest version by ``latest`` is kept."""

    column: str
    latest: tuple[str, ...] = ()
    kind: Literal["entity"] = "entity"


@dataclass(frozen=True, slots=True)
class YearWindows:
    """Partition a table by calendar year of ``field`` for fetches and count checks.

    ``scope_from`` drops earlier years from the table entirely (a reviewed
    scope, recorded in the manifest); otherwise earlier rows form one window.
    Rows whose field is null form one window. Later years than the current one
    form one window, so the windows always cover the whole scope.
    """

    field: str
    first_year: int
    scope_from: bool = False

    def __post_init__(self) -> None:
        if not 1990 <= self.first_year <= 2100:
            raise invalid("Window start year is outside the reviewed range.")


@dataclass(frozen=True, slots=True)
class FullSnapshot:
    """Fetch every in-scope row on each refresh; skip when the source is unchanged."""

    skip_if_unchanged: bool = True
    kind: Literal["full"] = "full"


@dataclass(frozen=True, slots=True)
class Incremental:
    """Fetch rows changed since the last revision; reconcile fully every few days.

    ``merge_on`` is the source's row identifier used to replace updated rows.
    Rows are merged on the source's row identifier; the merged row count must
    equal the source count (summed over the table's windows), or the run falls
    back to a full fetch in the same attempt.
    """

    reconcile_days: int = 7
    overlap_minutes: int = 60
    kind: Literal["incremental"] = "incremental"

    def __post_init__(self) -> None:
        if not 1 <= self.reconcile_days <= 31 or not 0 <= self.overlap_minutes <= 1440:
            raise invalid("Incremental refresh bounds are invalid.")


@dataclass(frozen=True, slots=True)
class Search:
    """Accent-insensitive full-text search over mapped text columns."""

    columns: tuple[str, ...]
    stemmer: Literal["spanish"] = "spanish"


@dataclass(frozen=True, slots=True)
class ServingCopy:
    """A sorted table in ``serving.duckdb``; ``where`` is reviewed SQL over mapped columns."""

    name: str
    sort_by: tuple[str, ...]
    where: str | None = None


def window_ids(windows: YearWindows | None, current_year: int) -> tuple[str, ...]:
    """Every window of a table in ``current_year``; together they cover its scope."""

    if windows is None:
        return ("all",)
    ids = [] if windows.scope_from else [f"lt{windows.first_year}"]
    ids += [str(year) for year in range(windows.first_year, current_year + 1)]
    ids.append(f"ge{current_year + 1}")
    if not windows.scope_from:
        ids.append("null")
    return tuple(ids)


def window_of(windows: YearWindows | None, year: float | None, current_year: int) -> str:
    """The window of a row whose window field has calendar year ``year`` (None: no value)."""

    if windows is None:
        return "all"
    if year is None:
        return "null"
    if year < windows.first_year:
        return f"lt{windows.first_year}"
    if year >= current_year + 1:
        return f"ge{current_year + 1}"
    return str(int(year // 1))


class TableSource(Protocol):
    def descriptor(self) -> dict[str, object]: ...


@dataclass(frozen=True, slots=True)
class TableColumn:
    """One column of ``rows.parquet`` with the definition that produced it."""

    name: str
    sql_type: str
    source: str | None
    role: str
    label: str


@dataclass(frozen=True, slots=True)
class TableDefinition:
    table_id: str
    title: str
    description: str
    grain: str
    source: TableSource
    fields: tuple[SourceField, ...]
    row_key: ContentKey | EntityKey
    refresh: FullSnapshot | Incremental
    sort_by: tuple[str, ...]
    windows: YearWindows | None = None
    search: Search | None = None
    serving: tuple[ServingCopy, ...] = ()
    missing_tokens: tuple[str, ...] = DEFAULT_MISSING
    # Rows failing a required column are kept in raw.parquet and counted; a
    # larger share than this fails the build and keeps the previous revision.
    reject_tolerance: float = 0.001
    notes: tuple[str, ...] = field(default=())

    def __post_init__(self) -> None:
        if not _TABLE.fullmatch(self.table_id):
            raise invalid("Table id must look like 'publisher.table'.")
        sources = [item.source for item in self.fields]
        if len(set(sources)) != len(sources) or not all(_SOURCE.fullmatch(s) for s in sources):
            raise invalid("Source fields must be unique valid identifiers.")
        mapped = self.mapped()
        if not mapped:
            raise invalid("A table needs at least one mapped column.")
        names = [column.name for column in self.columns()]
        if len(set(names)) != len(names):
            raise invalid("Output columns must be unique.")
        by_name = {item.use.name: item for item in mapped}
        fetched = set(self.fetched_sources())
        for item in mapped:
            use = item.use
            if not _OUTPUT.fullmatch(use.name) or use.name in _RESERVED:
                raise invalid("Mapped column name is invalid or reserved.")
            if use.search and use.type != "text":
                raise invalid("Only text columns can be searched.")
            if (use.type == "month_date") != (use.year_field is not None):
                raise invalid("A month_date column needs exactly one year field.")
            if use.year_field is not None and use.year_field not in fetched:
                raise invalid("The year field of a month_date column must be fetched.")
            key = use.key
            if key is not None and use.type != "text":
                raise invalid("Key columns are text.")
            if isinstance(key, NitKey) and key.kind_field is not None:
                if key.kind_field not in fetched:
                    raise invalid("A NIT kind field must be fetched.")
            if isinstance(key, MunicipalityKey):
                department = by_name.get(key.department)
                if department is None or not isinstance(department.use.key, DepartmentKey):
                    raise invalid("A municipality needs a department column in the table.")
        if isinstance(self.row_key, EntityKey):
            if self.row_key.column not in by_name or not by_name[self.row_key.column].use.required:
                raise invalid("The entity key must be a required mapped column.")
            if not set(self.row_key.latest) <= set(names):
                raise invalid("Version ordering columns must exist.")
        if not self.sort_by or not set(self.sort_by) <= set(names):
            raise invalid("Sort columns must exist.")
        if self.search is not None:
            searchable = {item.use.name for item in mapped if item.use.search}
            if not self.search.columns or set(self.search.columns) != searchable:
                raise invalid("Search columns must be exactly the searchable mapped columns.")
        elif any(item.use.search for item in mapped):
            raise invalid("Searchable columns need a search block.")
        copies = [copy.name for copy in self.serving]
        if len(set(copies)) != len(copies) or not all(
            _OUTPUT.fullmatch(name) and set(copy.sort_by) <= set(names)
            for name, copy in zip(copies, self.serving, strict=True)
        ):
            raise invalid("Serving copies must have unique names and known sort columns.")
        if self.windows is not None and self.windows.field not in sources:
            raise invalid("The window field must be a source field.")
        if not 0 <= self.reject_tolerance < 1:
            raise invalid("Reject tolerance must be a fraction.")

    # -- views over the field list --

    def mapped(self) -> tuple[SourceField, ...]:
        return tuple(item for item in self.fields if isinstance(item.use, Mapped))

    def passthrough(self) -> tuple[SourceField, ...]:
        return tuple(item for item in self.fields if isinstance(item.use, Passthrough))

    def excluded(self) -> tuple[SourceField, ...]:
        return tuple(item for item in self.fields if isinstance(item.use, Excluded))

    def fetched_sources(self) -> tuple[str, ...]:
        """Mapped and passthrough source fields, in source order: the explicit $select."""

        return tuple(item.source for item in self.fields if not isinstance(item.use, Excluded))

    def source_schema(self) -> dict[str, str]:
        return {item.source: item.source_type for item in self.fields}

    def columns(self) -> tuple[TableColumn, ...]:
        """Typed output columns of ``rows.parquet`` (after row_key and row_hash)."""

        result: list[TableColumn] = []
        for item in self.mapped():
            use = item.use
            source, label = item.source, use.label
            key = use.key
            if isinstance(key, NitKey):
                result += [
                    TableColumn(use.name, "VARCHAR", source, "nit", label),
                    TableColumn(f"{use.name}_dv", "VARCHAR", source, "nit_dv", label),
                    TableColumn(f"{use.name}_form", "VARCHAR", source, "nit_form", label),
                    TableColumn(f"{use.name}_digits", "VARCHAR", source, "nit_digits", label),
                ]
                if key.kind_field is not None:
                    result.append(
                        TableColumn(
                            f"{use.name}_kind", "VARCHAR", key.kind_field, "nit_kind", label
                        )
                    )
            elif isinstance(key, UnspscKey):
                result += [
                    TableColumn(use.name, "VARCHAR", source, "unspsc", label),
                    TableColumn(f"{use.name}_segment", "VARCHAR", source, "unspsc_segment", label),
                    TableColumn(f"{use.name}_family", "VARCHAR", source, "unspsc_family", label),
                    TableColumn(f"{use.name}_class", "VARCHAR", source, "unspsc_class", label),
                ]
            elif isinstance(key, UnspscListKey):
                result.append(TableColumn(use.name, "VARCHAR[]", source, "unspsc_list", label))
            elif isinstance(key, DepartmentKey | MunicipalityKey):
                result += [
                    TableColumn(use.name, "VARCHAR", source, "label", label),
                    TableColumn(f"{use.name}_code", "VARCHAR", source, key.role, label),
                ]
            elif isinstance(key, MunicipalityCodeKey):
                result.append(TableColumn(use.name, "VARCHAR", source, key.role, label))
            else:
                result.append(
                    TableColumn(use.name, DUCKDB_TYPES[use.type], source, use.type, label)
                )
        if self.search is not None:
            result.append(TableColumn("search_text", "VARCHAR", None, "search_text", "Search text"))
        return tuple(result)

    @property
    def definition_sha256(self) -> str:
        payload = asdict(self)
        payload["source"] = self.source.descriptor()
        return canonical_json_hash(payload)

    def descriptor(self) -> dict[str, object]:
        """The column dictionary published in every manifest."""

        return {
            "table_id": self.table_id,
            "title": self.title,
            "description": self.description,
            "grain": self.grain,
            "row_key": asdict(self.row_key),
            "refresh": asdict(self.refresh),
            "windows": None if self.windows is None else asdict(self.windows),
            "columns": [asdict(column) for column in self.columns()],
            "passthrough": [item.source for item in self.passthrough()],
            "excluded": {item.source: item.use.reason for item in self.excluded()},
            "notes": list(self.notes),
        }


def build_header(definition: TableDefinition, *, with_updated_at: bool) -> tuple[str, ...]:
    """Fetched columns: source row id (``:id``), optional update time, then every fetched field."""

    extra = (":updated_at",) if with_updated_at else ()
    return (":id", *extra, *definition.fetched_sources())
