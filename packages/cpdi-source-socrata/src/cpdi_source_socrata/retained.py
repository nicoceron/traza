"""Socrata sources for retained tables: metadata binding and SoQL plans; no IO.

A retained table reads a Socrata dataset through paged SoQL CSV with an
explicit ``$select`` of the definition's mapped and passthrough fields, so
excluded (personal) fields are never requested. Pages use keyset paging on the
system row identifier ``:id`` across the table's whole scope in one pass.

Row counts are checked per calendar-year window of the definition's window
field with one grouped count query (``date_extract_y`` or the numeric year),
because per-window count queries take minutes each on the larger datasets
(measured 2026-10-03: contracts 111 s for one year, 149 s for all years in one
grouped query; contract changes timed out on an unfiltered ``count(*)``).

SoQL references: https://dev.socrata.com/docs/queries/ (``$select``, ``$where``,
``$group``, ``$order``, ``$limit``), https://dev.socrata.com/docs/system-fields.html
(``:id``, ``:updated_at``), https://dev.socrata.com/docs/functions/date_extract_y.html
and https://dev.socrata.com/docs/paging.html.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Literal

from cpdi_contracts import ContractViolation, canonical_json_hash
from cpdi_lakehouse import Incremental, TableDefinition, build_header, window_ids, window_of
from cpdi_source_socrata.view_metadata import SocrataMetadataError, parse_view_metadata

ROW_ID = ":id"
UPDATED_AT = ":updated_at"
_DATASET_ID = re.compile(r"^[a-z0-9]{4}-[a-z0-9]{4}$")
_HOST = re.compile(r"^[a-z0-9.-]{3,100}$")
_ROW_IDENTIFIER = re.compile(r"^row-[a-z0-9._~-]{1,60}$")
# Socrata metadata types a retained table may request; other types need review.
SOURCE_TYPES = frozenset(
    {"text", "number", "calendar_date", "url", "checkbox", "fixed_timestamp", "floating_timestamp"}
)
_DATE_TYPES = frozenset({"calendar_date", "floating_timestamp", "fixed_timestamp"})


@dataclass(frozen=True, slots=True)
class SocrataSource:
    """Where a retained table comes from and the terms it is published under."""

    dataset_id: str
    title: str
    publisher: str
    licence: str
    licence_id: str
    host: str = "www.datos.gov.co"
    # Rows per CSV page; Socrata honours large $limit values on SODA 2.1.
    page_rows: int = 100_000

    def __post_init__(self) -> None:
        if (
            not _DATASET_ID.fullmatch(self.dataset_id)
            or not _HOST.fullmatch(self.host)
            or not 1_000 <= self.page_rows <= 200_000
        ):
            raise ContractViolation("Socrata source is invalid.", code="TABLE_DEFINITION_INVALID")

    @property
    def landing_page(self) -> str:
        return f"https://{self.host}/d/{self.dataset_id}"

    @property
    def metadata_url(self) -> str:
        return f"https://{self.host}/api/views/{self.dataset_id}.json"

    @property
    def csv_url(self) -> str:
        return f"https://{self.host}/resource/{self.dataset_id}.csv"

    @property
    def json_url(self) -> str:
        return f"https://{self.host}/resource/{self.dataset_id}.json"

    def descriptor(self) -> dict[str, object]:
        return {
            "kind": "socrata",
            "dataset_id": self.dataset_id,
            "host": self.host,
            "title": self.title,
            "publisher": self.publisher,
            "licence": self.licence,
            "licence_id": self.licence_id,
            "landing_page": self.landing_page,
            "page_rows": self.page_rows,
        }


def socrata(definition: TableDefinition) -> SocrataSource:
    if not isinstance(definition.source, SocrataSource):
        raise ContractViolation("Table is not a Socrata table.", code="TABLE_DEFINITION_INVALID")
    return definition.source


def validate_definition(definition: TableDefinition) -> None:
    """Socrata-specific checks the generic definition cannot know."""

    socrata(definition)
    if {item.source_type for item in definition.fields} - SOURCE_TYPES:
        raise ContractViolation(
            "Definition uses an unreviewed Socrata type.", code="TABLE_DEFINITION_INVALID"
        )
    if definition.windows is not None:
        kind = definition.source_schema()[definition.windows.field]
        if kind not in _DATE_TYPES | {"number"}:
            raise ContractViolation(
                "Window field must be a date or a year.", code="TABLE_DEFINITION_INVALID"
            )


# --- metadata ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SchemaBinding:
    """How a definition binds to the live source schema.

    ``bound``: every fetched field exists with its reviewed type and nothing
    is unclassified. ``drift``: fetched fields bind, but the source has fields
    the definition does not classify (they are never requested; a person must
    classify them). ``broken``: a fetched field is missing or changed type, or
    the dataset identity or licence changed; a refresh must not run.
    """

    table_id: str
    dataset_id: str
    status: Literal["bound", "drift", "broken"]
    code: str | None
    rows_updated_at: int | None = None
    view_last_modified: int | None = None
    licence_id: str | None = None
    missing: tuple[str, ...] = ()
    retyped: tuple[str, ...] = ()
    unclassified: tuple[str, ...] = ()
    excluded_absent: tuple[str, ...] = ()
    schema_sha256: str | None = None

    def receipt(self) -> dict[str, object]:
        return {
            "table_id": self.table_id,
            "dataset_id": self.dataset_id,
            "status": self.status,
            "code": self.code,
            "rows_updated_at": self.rows_updated_at,
            "view_last_modified": self.view_last_modified,
            "licence_id": self.licence_id,
            "missing_fields": list(self.missing),
            "retyped_fields": list(self.retyped),
            "unclassified_fields": list(self.unclassified),
            "excluded_fields_absent": list(self.excluded_absent),
            "schema_sha256": self.schema_sha256,
        }


def bind_schema(definition: TableDefinition, payload: object) -> SchemaBinding:
    """Bind a definition to live view metadata; reports drift instead of raising."""

    source = socrata(definition)
    try:
        view = parse_view_metadata(payload, source.dataset_id)
    except SocrataMetadataError as error:
        code = {
            "identity": "TABLE_SOURCE_IDENTITY_CHANGED",
            "revision": "TABLE_SOURCE_REVISION_INVALID",
            "columns": "TABLE_SOURCE_SCHEMA_CHANGED",
        }[error.reason]
        return SchemaBinding(definition.table_id, source.dataset_id, "broken", code)
    declared = definition.source_schema()
    fetched = set(definition.fetched_sources())
    missing = tuple(sorted(name for name in fetched if name not in view.columns))
    retyped = tuple(
        sorted(
            name
            for name in fetched
            if name in view.columns and view.columns[name] != declared[name]
        )
    )
    unclassified = tuple(sorted(set(view.columns) - set(declared)))
    code = None
    if missing or retyped:
        code = "TABLE_SOURCE_SCHEMA_CHANGED"
    elif view.licence_id != source.licence_id:
        code = "TABLE_SOURCE_TERMS_CHANGED"
    return SchemaBinding(
        table_id=definition.table_id,
        dataset_id=source.dataset_id,
        status="broken" if code else "drift" if unclassified else "bound",
        code=code,
        rows_updated_at=view.rows_updated_at,
        view_last_modified=view.view_last_modified,
        licence_id=view.licence_id,
        missing=missing,
        retyped=retyped,
        unclassified=unclassified,
        excluded_absent=tuple(sorted(set(declared) - fetched - set(view.columns))),
        schema_sha256=canonical_json_hash(dict(sorted(view.columns.items()))),
    )


# --- SoQL plans -------------------------------------------------------------------


def header(definition: TableDefinition) -> tuple[str, ...]:
    """The exact CSV columns requested: row identifier, update time if incremental, fields."""

    return build_header(definition, with_updated_at=isinstance(definition.refresh, Incremental))


def scope(definition: TableDefinition) -> str | None:
    """The reviewed SoQL scope of the whole table, or None for every row."""

    windows = definition.windows
    if windows is None or not windows.scope_from:
        return None
    if definition.source_schema()[windows.field] == "number":
        return f"{windows.field} >= {windows.first_year}"
    return f"{windows.field} >= '{windows.first_year:04d}-01-01T00:00:00'"


def _and(*clauses: str | None) -> str:
    present = [clause for clause in clauses if clause]
    if len(present) == 1:
        return present[0]
    return " AND ".join(f"({clause})" for clause in present)


def updated_since(timestamp: datetime) -> str:
    """SoQL predicate for rows changed at or after ``timestamp`` (UTC, milliseconds)."""

    value = timestamp.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3]
    return f"{UPDATED_AT} >= '{value}'"


def page_query(
    definition: TableDefinition, *, where: str | None, after: str | None, limit: int
) -> list[tuple[str, str]]:
    """One keyset page: rows of ``where`` after ``after`` in ``:id`` order."""

    if after is not None:
        row_identifier(after)
    if not 1 <= limit <= 200_000:
        raise ContractViolation("Page size is invalid.", code="TABLE_DEFINITION_INVALID")
    clause = _and(where, f"{ROW_ID} > '{after}'" if after is not None else None)
    query = [("$select", ",".join(header(definition)))]
    if clause:
        query.append(("$where", clause))
    query += [("$order", f"{ROW_ID} ASC"), ("$limit", str(limit))]
    return query


def window_count_query(definition: TableDefinition) -> list[tuple[str, str]]:
    """One grouped count of the whole dataset by calendar year of the window field.

    The query never filters: on these datasets a filtered count scans as long as
    an unfiltered one or longer (plans, 2026-10-03: 372 s for ``annio`` in one
    year, 44 s for all years grouped). Years outside a reviewed scope are
    dropped when the counts are read.
    """

    windows = definition.windows
    if windows is None:
        return [("$select", "count(*) AS n")]
    field = windows.field
    year = f"date_extract_y({field})" if definition.source_schema()[field] in _DATE_TYPES else field
    return [("$select", f"{year} AS y, count(*) AS n"), ("$group", "y")]


def _invalid_count() -> ContractViolation:
    return ContractViolation("Source count is invalid.", code="TABLE_SOURCE_COUNT_INVALID")


def _year(value: object) -> float | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise _invalid_count()
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise _invalid_count() from None
    if not number.is_finite():
        raise _invalid_count()
    return float(number)


def parse_window_counts(
    definition: TableDefinition, payload: object, current_year: int
) -> dict[str, int]:
    """Source rows per window, with every window of ``current_year`` present (zero or more).

    Groups outside a reviewed scope (earlier years, or no year) are not part of
    the table and are dropped.
    """

    counts = dict.fromkeys(window_ids(definition.windows, current_year), 0)
    scoped = definition.windows is not None and definition.windows.scope_from
    grouped = definition.windows is not None
    if (
        not isinstance(payload, list)
        or len(payload) > 10_000
        or (not grouped and len(payload) != 1)
    ):
        raise _invalid_count()
    allowed = {"y", "n"} if grouped else {"n"}
    for item in payload:
        if not isinstance(item, dict) or "n" not in item or set(item) - allowed:
            raise _invalid_count()
        rows = item["n"]
        if not isinstance(rows, str) or not re.fullmatch(r"[0-9]{1,12}", rows):
            raise _invalid_count()
        year = _year(item.get("y"))
        if scoped and (year is None or year < definition.windows.first_year):
            continue
        window = window_of(definition.windows, year, current_year)
        if window not in counts:
            # A year outside the reviewed scope came back from a scoped query.
            raise ContractViolation(
                "Source count has an unexpected window.", code="TABLE_SOURCE_COUNT_INVALID"
            )
        counts[window] += int(rows)
    return counts


def row_identifier(value: str) -> str:
    if not isinstance(value, str) or not _ROW_IDENTIFIER.fullmatch(value):
        raise ContractViolation("Row identifier is invalid.", code="TABLE_SOURCE_ROW_ID_INVALID")
    return value
