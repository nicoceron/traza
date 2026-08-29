"""P17-owned immutable query definitions and dependency protocols."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import pyarrow as pa

from cpdi_contracts import JsonValue, QueryLimits, ReadContext, SqlPolicyDecision


@dataclass(frozen=True, slots=True)
class CompiledQuery:
    decision: SqlPolicyDecision
    sql: str
    bound_parameters: tuple[object, ...]


class QueryExecutor(Protocol):
    def execute(
        self,
        sql: str,
        parameters: Sequence[object],
        limits: QueryLimits,
        context: ReadContext,
    ) -> pa.Table: ...


class QueryAuditSink(Protocol):
    def record(self, event: Mapping[str, JsonValue]) -> None: ...


@dataclass(frozen=True, slots=True)
class ApprovedQueryParameter:
    name: str
    type: Literal["string", "integer", "number", "boolean", "date", "datetime"]
    required: bool = True
    min_length: int | None = None
    max_length: int | None = None
    pattern: str | None = None
    allowed_values: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ApprovedQueryDefinition:
    approved_query_id: str
    version: int
    sql: str
    parameters: tuple[ApprovedQueryParameter, ...]
    limits: QueryLimits
    allowed_view_names: tuple[str, ...]
    approval_status: Literal["approved", "retired"] = "approved"
    source_readiness: Literal["validated_source", "source_pending"] = "validated_source"
    display_name: str = ""
    source_dependencies: tuple[str, ...] = ()
    grain: tuple[str, ...] = ()
    release_columns: tuple[str, ...] = ()
    result_columns: tuple[str, ...] = ()
    max_period_days: int | None = None


class ApprovedQueryRegistry:
    def __init__(self, definitions: Sequence[ApprovedQueryDefinition]) -> None:
        self._definitions: dict[str, ApprovedQueryDefinition] = {}
        for definition in definitions:
            if definition.approved_query_id in self._definitions:
                raise ValueError("APPROVED_QUERY_ID_DUPLICATE")
            if definition.version < 1:
                raise ValueError("APPROVED_QUERY_VERSION_INVALID")
            names = [parameter.name for parameter in definition.parameters]
            if len(names) != len(set(names)):
                raise ValueError("APPROVED_QUERY_PARAMETER_DUPLICATE")
            if definition.limits.max_rows < 1:
                raise ValueError("APPROVED_QUERY_RESULT_CAP_REQUIRED")
            if definition.max_period_days is not None and definition.max_period_days < 1:
                raise ValueError("APPROVED_QUERY_PERIOD_CAP_INVALID")
            if definition.release_columns and not set(definition.release_columns).issubset(
                definition.result_columns
            ):
                raise ValueError("APPROVED_QUERY_RELEASE_COLUMNS_INVALID")
            self._definitions[definition.approved_query_id] = definition

    def get(self, approved_query_id: str) -> ApprovedQueryDefinition:
        try:
            return self._definitions[approved_query_id]
        except KeyError:
            from cpdi_contracts import NotFound

            raise NotFound(
                "Approved analytical query was not found.",
                code="APPROVED_QUERY_NOT_FOUND",
            ) from None

    def list(self) -> tuple[ApprovedQueryDefinition, ...]:
        return tuple(self._definitions[key] for key in sorted(self._definitions))


def validate_approved_parameter(parameter: ApprovedQueryParameter, value: Any) -> object:
    if parameter.type == "string":
        if not isinstance(value, str):
            raise TypeError(parameter.name)
        if parameter.min_length is not None and len(value) < parameter.min_length:
            raise ValueError(parameter.name)
        if parameter.max_length is not None and len(value) > parameter.max_length:
            raise ValueError(parameter.name)
        if parameter.pattern is not None and re.fullmatch(parameter.pattern, value) is None:
            raise ValueError(parameter.name)
        if parameter.allowed_values and value not in parameter.allowed_values:
            raise ValueError(parameter.name)
        return value
    if parameter.type == "integer":
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError(parameter.name)
        return value
    if parameter.type == "number":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise TypeError(parameter.name)
        return value
    if parameter.type == "boolean":
        if not isinstance(value, bool):
            raise TypeError(parameter.name)
        return value
    if parameter.type in {"date", "datetime"}:
        if not isinstance(value, str):
            raise TypeError(parameter.name)
        from datetime import date, datetime

        if parameter.type == "date":
            date.fromisoformat(value)
        else:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        return value
    raise TypeError(parameter.name)


def validate_approved_parameters(
    definition: ApprovedQueryDefinition,
    parameters: Mapping[str, JsonValue],
) -> dict[str, JsonValue]:
    """Validate a closed parameter set and cross-field temporal scope."""

    expected = {parameter.name: parameter for parameter in definition.parameters}
    unknown = set(parameters) - set(expected)
    missing = {
        name
        for name, parameter in expected.items()
        if parameter.required and name not in parameters
    }
    if unknown or missing:
        raise ValueError("APPROVED_QUERY_PARAMETER_SET_MISMATCH")

    validated: dict[str, JsonValue] = {}
    try:
        for name, parameter in expected.items():
            if name in parameters:
                validated[name] = validate_approved_parameter(parameter, parameters[name])  # type: ignore[assignment]
            elif not parameter.required:
                validated[name] = None
    except (TypeError, ValueError):
        raise ValueError("APPROVED_QUERY_PARAMETER_TYPE_MISMATCH") from None

    if "period_start" in validated and "period_end" in validated:
        from datetime import date

        start = date.fromisoformat(str(validated["period_start"]))
        end = date.fromisoformat(str(validated["period_end"]))
        if start > end:
            raise ValueError("APPROVED_QUERY_PERIOD_ORDER_INVALID")
        if (
            definition.max_period_days is not None
            and (end - start).days > definition.max_period_days
        ):
            raise ValueError("APPROVED_QUERY_PERIOD_RANGE_EXCEEDED")
    return validated


__all__ = [
    "ApprovedQueryDefinition",
    "ApprovedQueryParameter",
    "ApprovedQueryRegistry",
    "CompiledQuery",
    "QueryAuditSink",
    "QueryExecutor",
    "validate_approved_parameter",
    "validate_approved_parameters",
]
