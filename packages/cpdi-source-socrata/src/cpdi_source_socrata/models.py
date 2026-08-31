"""Pure Socrata planning and reconciliation value objects."""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from itertools import pairwise
from typing import Any, Literal

from cpdi_contracts import ContractViolation

_IDENTIFIER = re.compile(r"^:?[A-Za-z_][A-Za-z0-9_]*$")
_ASCII_DIGITS = re.compile(r"[0-9]+")
_ISO_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_ISO_DATETIME = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}[T ]"
    r"[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?"
    r"(?:Z|[+-][0-9]{2}:[0-9]{2})?$"
)
_MAX_FILTER_TEXT = 512
_MAX_FILTER_VALUES = 100
_MAX_PARTITIONS = 10_000
_SYSTEM_FIELDS = (":id", ":version", ":created_at", ":updated_at")
_DIRECTLY_PROTECTED_TOKENS = frozenset(
    {
        "account",
        "address",
        "banco",
        "bank",
        "card",
        "cedula",
        "celular",
        "contact",
        "contacto",
        "correo",
        "cuenta",
        "direccion",
        "email",
        "fax",
        "iban",
        "mobile",
        "phone",
        "ssn",
        "tarjeta",
        "telefono",
    }
)
_PERSON_ROLE_TOKENS = frozenset(
    {"representante", "representative", "supervisor", "ordenador", "spending", "officer"}
)
_PERSON_IDENTITY_TOKENS = frozenset(
    {
        "cedula",
        "document",
        "documento",
        "identificacion",
        "identification",
        "id",
        "name",
        "nombre",
        "persona",
        "personal",
    }
)
_PERSON_ONLY_PATTERNS = frozenset(
    {
        "cedula",
        "document_personal",
        "documento_personal",
        "fecha_nacimiento",
        "id_persona",
        "identificacion_personal",
        "identificacion_persona",
        "numero_de_cedula",
        "numero_de_documento_persona",
        "personal_id",
        "person_id",
        "social_security_number",
    }
)
_ROLE_ONLY_FIELDS = frozenset(
    {
        "legal_representative",
        "representante_legal",
        "spending_officer",
        "supervisor",
        "ordenador_del_gasto",
    }
)


def _violation(message: str, code: str, *, field: str | None = None) -> ContractViolation:
    return ContractViolation(message, code=code, field=field)


def _identifier(value: object, *, field: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value.strip()):
        raise _violation(
            "Socrata column identifier is invalid.", "SOCRATA_IDENTIFIER_INVALID", field=field
        )
    return value.strip()


def _protected_identifier(identifier: str) -> bool:
    normalized = unicodedata.normalize("NFKD", identifier.casefold())
    normalized = "".join(
        character for character in normalized if not unicodedata.combining(character)
    )
    tokens = {token for token in re.split(r"[^a-z0-9]+", normalized) if token}
    if normalized in _PERSON_ONLY_PATTERNS or normalized in _ROLE_ONLY_FIELDS:
        return True
    if tokens.intersection(_DIRECTLY_PROTECTED_TOKENS):
        return True
    return bool(
        tokens.intersection(_PERSON_ROLE_TOKENS) and tokens.intersection(_PERSON_IDENTITY_TOKENS)
    )


def _safe_filter_value(value: object, *, field: str) -> str | int | float | bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float) and not isinstance(value, bool):
        if isinstance(value, float) and not math.isfinite(value):
            raise _violation(
                "Socrata filter number is invalid.", "SOCRATA_FILTER_INVALID", field=field
            )
        return value
    if isinstance(value, str) and 0 < len(value) <= _MAX_FILTER_TEXT:
        if any(ord(character) < 32 for character in value):
            raise _violation(
                "Socrata filter text contains control characters.",
                "SOCRATA_FILTER_INVALID",
                field=field,
            )
        return value
    raise _violation("Socrata filter value is invalid.", "SOCRATA_FILTER_INVALID", field=field)


def _normalized_digits_filter_value(value: object, *, field: str) -> str:
    if (
        not isinstance(value, str)
        or not 0 < len(value) <= _MAX_FILTER_TEXT
        or _ASCII_DIGITS.fullmatch(value) is None
    ):
        raise _violation(
            "Socrata normalized-digits filter value must be a non-empty ASCII digits-only string.",
            "SOCRATA_FILTER_INVALID",
            field=field,
        )
    return value


def _quote(value: str | int | float | bool) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    return "'" + value.replace("'", "''") + "'"


FilterOperator = Literal[
    "=",
    "!=",
    "<",
    "<=",
    ">",
    ">=",
    "in",
    "between",
    "is_null",
    "is_not_null",
    "normalized_digits_eq",
]


@dataclass(frozen=True, slots=True)
class SocrataFilter:
    """One typed, bounded predicate rendered by the connector, never caller SQL."""

    column: str
    operator: FilterOperator
    value: tuple[str | int | float | bool, ...] = ()

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> SocrataFilter:
        if set(value) - {"column", "operator", "value"}:
            raise _violation("Socrata filter contains unknown fields.", "SOCRATA_FILTER_INVALID")
        column = _identifier(value.get("column"), field="column")
        if _protected_identifier(column):
            raise _violation(
                "Personal, contact, or bank columns are not extractable.",
                "SOCRATA_PROTECTED_COLUMN",
                field=column,
            )
        raw_operator = value.get("operator")
        if not isinstance(raw_operator, str):
            raise _violation(
                "Socrata filter operator is not allowed.",
                "SOCRATA_FILTER_OPERATOR_INVALID",
                field="operator",
            )
        aliases = {"is null": "is_null", "is not null": "is_not_null"}
        operator = aliases.get(raw_operator, raw_operator)
        if operator not in {
            "=",
            "!=",
            "<",
            "<=",
            ">",
            ">=",
            "in",
            "between",
            "is_null",
            "is_not_null",
            "normalized_digits_eq",
        }:
            raise _violation(
                "Socrata filter operator is not allowed.",
                "SOCRATA_FILTER_OPERATOR_INVALID",
                field="operator",
            )
        raw_value = value.get("value")
        if operator in {"is_null", "is_not_null"}:
            if raw_value is not None:
                raise _violation(
                    "Null filters cannot carry a value.", "SOCRATA_FILTER_INVALID", field="value"
                )
            values: tuple[str | int | float | bool, ...] = ()
        elif operator in {"in", "between"}:
            if not isinstance(raw_value, Sequence) or isinstance(raw_value, str):
                raise _violation(
                    "Set filters require a list of values.", "SOCRATA_FILTER_INVALID", field="value"
                )
            if not raw_value or len(raw_value) > (_MAX_FILTER_VALUES if operator == "in" else 2):
                raise _violation(
                    "Socrata filter value count is out of bounds.",
                    "SOCRATA_FILTER_INVALID",
                    field="value",
                )
            values = tuple(_safe_filter_value(item, field="value") for item in raw_value)
            if operator == "between" and values[0] >= values[1]:
                raise _violation(
                    "Between filter bounds must be ordered.",
                    "SOCRATA_FILTER_INVALID",
                    field="value",
                )
        elif operator == "normalized_digits_eq":
            values = (_normalized_digits_filter_value(raw_value, field="value"),)
        else:
            values = (_safe_filter_value(raw_value, field="value"),)
        return cls(column=column, operator=operator, value=values)

    def to_soql(self) -> str:
        if self.operator == "is_null":
            return f"{self.column} IS NULL"
        if self.operator == "is_not_null":
            return f"{self.column} IS NOT NULL"
        if self.operator == "normalized_digits_eq":
            normalized_column = (
                f"replace(replace(replace({self.column}, '.', ''), '-', ''), ' ', '')"
            )
            return f"{normalized_column} = {_quote(self.value[0])}"
        if self.operator == "in":
            return f"{self.column} IN (" + ", ".join(_quote(value) for value in self.value) + ")"
        if self.operator == "between":
            return f"{self.column} BETWEEN {_quote(self.value[0])} AND {_quote(self.value[1])}"
        return f"{self.column} {self.operator} {_quote(self.value[0])}"

    def __post_init__(self) -> None:
        column = _identifier(self.column, field="column")
        if column != self.column:
            raise _violation(
                "Socrata column identifier is invalid.",
                "SOCRATA_IDENTIFIER_INVALID",
                field="column",
            )
        if _protected_identifier(column):
            raise _violation(
                "Personal, contact, or bank columns are not extractable.",
                "SOCRATA_PROTECTED_COLUMN",
                field=column,
            )
        if not isinstance(self.operator, str) or self.operator not in {
            "=",
            "!=",
            "<",
            "<=",
            ">",
            ">=",
            "in",
            "between",
            "is_null",
            "is_not_null",
            "normalized_digits_eq",
        }:
            raise _violation(
                "Socrata filter operator is not allowed.",
                "SOCRATA_FILTER_OPERATOR_INVALID",
                field="operator",
            )
        if not isinstance(self.value, tuple):
            raise _violation(
                "Socrata filter value is invalid.", "SOCRATA_FILTER_INVALID", field="value"
            )
        if self.operator in {"is_null", "is_not_null"}:
            if self.value:
                raise _violation(
                    "Null filters cannot carry a value.", "SOCRATA_FILTER_INVALID", field="value"
                )
            return
        expected = 2 if self.operator == "between" else 1
        if self.operator == "in":
            if not 1 <= len(self.value) <= _MAX_FILTER_VALUES:
                raise _violation(
                    "Socrata filter value count is out of bounds.",
                    "SOCRATA_FILTER_INVALID",
                    field="value",
                )
        elif len(self.value) != expected:
            raise _violation(
                "Socrata filter value count is invalid.", "SOCRATA_FILTER_INVALID", field="value"
            )
        for item in self.value:
            if self.operator == "normalized_digits_eq":
                _normalized_digits_filter_value(item, field="value")
            else:
                _safe_filter_value(item, field="value")
        if self.operator == "between" and self.value[0] >= self.value[1]:
            raise _violation(
                "Between filter bounds must be ordered.", "SOCRATA_FILTER_INVALID", field="value"
            )


@dataclass(frozen=True, slots=True)
class SocrataPartitionWindow:
    """One finite half-open partition with a previously observed row count."""

    start: str
    end: str
    row_count: int

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> SocrataPartitionWindow:
        start = value.get("start")
        end = value.get("end")
        if not isinstance(start, str) or not isinstance(end, str):
            raise _violation(
                "Partition bounds must be ISO date/time text.", "SOCRATA_PARTITION_INVALID"
            )
        try:
            start_value = _parse_datetime(start)
            end_value = _parse_datetime(end)
        except ValueError:
            raise _violation(
                "Partition bounds must be ISO date/time text.", "SOCRATA_PARTITION_INVALID"
            ) from None
        if start_value >= end_value:
            raise _violation("Partition bounds must be ordered.", "SOCRATA_PARTITION_INVALID")
        row_count = value.get("row_count")
        if isinstance(row_count, bool) or not isinstance(row_count, int) or row_count < 0:
            raise _violation(
                "Partition row_count must be a non-negative integer.",
                "SOCRATA_PARTITION_COUNT_INVALID",
            )
        return cls(start=start, end=end, row_count=row_count)


def _parse_datetime(value: str) -> datetime:
    if _ISO_DATE.fullmatch(value):
        parsed = datetime.combine(date.fromisoformat(value), datetime.min.time())
    elif _ISO_DATETIME.fullmatch(value):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        raise ValueError("invalid ISO date/time")
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class SocrataExtractionPolicy:
    """Dataset policy accepted under ``source_metadata.extraction_policy``.

    Exportable mapping shape::

        {
            "columns": ["fecha_de_publicacion_del", "valor"],
            "filters": [{"column": "estado", "operator": "=", "value": "Activo"}],
            "partition_column": "fecha_de_publicacion_del",
            "partition_windows": [{"start": "2024-01-01", "end": "2024-02-01", "row_count": 50000}],
            "disable_full_export": true,
        }

    System fields are appended automatically. Policies reject protected
    personal/contact/bank identifiers and require explicit export disablement
    whenever projection or partitioning is active.
    """

    selected_columns: tuple[str, ...] = ()
    filters: tuple[SocrataFilter, ...] = ()
    partition_column: str | None = None
    partition_windows: tuple[SocrataPartitionWindow, ...] = ()
    disable_full_export: bool = False

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> SocrataExtractionPolicy:
        allowed = {
            "columns",
            "filters",
            "partition_column",
            "partition_windows",
            "disable_full_export",
        }
        unknown = set(value) - allowed
        if unknown:
            raise _violation(
                "Socrata extraction policy contains unknown fields.", "SOCRATA_POLICY_INVALID"
            )
        raw_columns = value.get("columns", ())
        if not isinstance(raw_columns, Sequence) or isinstance(raw_columns, str):
            raise _violation(
                "Socrata policy columns must be a list.", "SOCRATA_POLICY_INVALID", field="columns"
            )
        selected: list[str] = []
        for index, raw_column in enumerate(raw_columns):
            column = _identifier(raw_column, field=f"columns[{index}]")
            if _protected_identifier(column):
                raise _violation(
                    "Personal, contact, or bank columns are not extractable.",
                    "SOCRATA_PROTECTED_COLUMN",
                    field=column,
                )
            if column.casefold() not in {item.casefold() for item in selected}:
                selected.append(column)
        raw_filters = value.get("filters", ())
        if not isinstance(raw_filters, Sequence) or isinstance(raw_filters, str):
            raise _violation(
                "Socrata policy filters must be a list.", "SOCRATA_POLICY_INVALID", field="filters"
            )
        filters_list: list[SocrataFilter] = []
        for item in raw_filters:
            if not isinstance(item, Mapping):
                raise _violation("Socrata filter must be an object.", "SOCRATA_FILTER_INVALID")
            filters_list.append(SocrataFilter.from_mapping(item))
        filters = tuple(filters_list)
        raw_partition_column = value.get("partition_column")
        partition_column = None
        if raw_partition_column is not None:
            partition_column = _identifier(raw_partition_column, field="partition_column")
            if _protected_identifier(partition_column):
                raise _violation(
                    "Personal, contact, or bank columns are not extractable.",
                    "SOCRATA_PROTECTED_COLUMN",
                    field=partition_column,
                )
        raw_windows = value.get("partition_windows", ())
        if not isinstance(raw_windows, Sequence) or isinstance(raw_windows, str):
            raise _violation(
                "Socrata partition_windows must be a list.",
                "SOCRATA_POLICY_INVALID",
                field="partition_windows",
            )
        if len(raw_windows) > _MAX_PARTITIONS:
            raise _violation(
                "Socrata partition count exceeds the limit.", "SOCRATA_PARTITION_LIMIT"
            )
        windows_list: list[SocrataPartitionWindow] = []
        for item in raw_windows:
            if not isinstance(item, Mapping):
                raise _violation(
                    "Socrata partition must be an object.", "SOCRATA_PARTITION_INVALID"
                )
            windows_list.append(SocrataPartitionWindow.from_mapping(item))
        windows = tuple(windows_list)
        if bool(windows) != bool(partition_column):
            raise _violation(
                "Partition column and windows must be provided together.",
                "SOCRATA_PARTITION_INVALID",
            )
        for before, after in pairwise(windows):
            if _parse_datetime(before.end) > _parse_datetime(after.start):
                raise _violation(
                    "Partition windows must be ordered and non-overlapping.",
                    "SOCRATA_PARTITION_OVERLAP",
                )
        disable = value.get("disable_full_export", False)
        if not isinstance(disable, bool):
            raise _violation(
                "disable_full_export must be boolean.",
                "SOCRATA_POLICY_INVALID",
                field="disable_full_export",
            )
        if (selected or windows) and not disable:
            raise _violation(
                "Projection or partitioning requires explicit full-export disablement.",
                "SOCRATA_FULL_EXPORT_MUST_BE_DISABLED",
            )
        return cls(tuple(selected), filters, partition_column, windows, disable)

    @property
    def projection_active(self) -> bool:
        return bool(self.selected_columns)

    @property
    def partitioning_active(self) -> bool:
        return bool(self.partition_windows)

    @property
    def effective_columns(self) -> tuple[str, ...]:
        selected = list(self.selected_columns)
        seen = {item.casefold() for item in selected}
        for system_field in _SYSTEM_FIELDS:
            if system_field.casefold() not in seen:
                selected.append(system_field)
                seen.add(system_field.casefold())
        return tuple(selected)

    def where_for(self, window: SocrataPartitionWindow | None = None) -> tuple[SocrataFilter, ...]:
        if window is None:
            return self.filters
        if self.partition_column is None:
            raise _violation("Partition column is required.", "SOCRATA_PARTITION_INVALID")
        return (
            *self.filters,
            SocrataFilter(self.partition_column, ">=", (window.start,)),
            SocrataFilter(self.partition_column, "<", (window.end,)),
        )


def policy_from_metadata(metadata: Mapping[str, Any]) -> SocrataExtractionPolicy | None:
    """Parse an optional dataset policy while leaving ordinary assets unchanged."""
    raw = metadata.get("extraction_policy")
    if raw is None:
        raw = metadata.get("socrata_extraction_policy")
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise _violation("Socrata extraction policy must be an object.", "SOCRATA_POLICY_INVALID")
    return SocrataExtractionPolicy.from_mapping(raw)


@dataclass(frozen=True, slots=True)
class SocrataCapabilities:
    """Capabilities observed for one Socrata asset."""

    soda3_query: bool
    soda3_export: bool
    soda2: bool
    app_token_required: bool


@dataclass(frozen=True, slots=True)
class SocrataPage:
    """One deterministic page in a snapshot plan."""

    page_number: int
    offset: int
    limit: int
    api_version: Literal["soda3", "soda2"]
    url: str
    query: tuple[tuple[str, str], ...]
    ordering: str
    identity_field: str


@dataclass(frozen=True, slots=True)
class SocrataPaginationProof:
    """Evidence that observed page identities form one stable, complete stream."""

    valid: bool
    observed_count: int
    expected_count: int | None
    first_identity: str | None
    last_identity: str | None
    duplicate_identities: tuple[str, ...]
    non_monotonic_boundaries: tuple[tuple[str, str], ...]
    missing_expected_identities: tuple[str, ...]
    unexpected_identities: tuple[str, ...]
    warning_codes: tuple[str, ...]


__all__ = [
    "SocrataCapabilities",
    "SocrataExtractionPolicy",
    "SocrataFilter",
    "SocrataPage",
    "SocrataPaginationProof",
    "SocrataPartitionWindow",
    "policy_from_metadata",
]
