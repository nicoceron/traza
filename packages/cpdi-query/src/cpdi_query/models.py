"""P17-owned immutable query definitions and dependency protocols."""

from __future__ import annotations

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


@dataclass(frozen=True, slots=True)
class ApprovedQueryDefinition:
    approved_query_id: str
    version: int
    sql: str
    parameters: tuple[ApprovedQueryParameter, ...]
    limits: QueryLimits
    allowed_view_names: tuple[str, ...]
    approval_status: Literal["approved", "retired"] = "approved"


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


__all__ = [
    "ApprovedQueryDefinition",
    "ApprovedQueryParameter",
    "ApprovedQueryRegistry",
    "CompiledQuery",
    "QueryAuditSink",
    "QueryExecutor",
    "validate_approved_parameter",
]
