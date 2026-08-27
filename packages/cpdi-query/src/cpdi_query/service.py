"""Bounded analytical query execution, hashing, and mandatory audit events."""

from __future__ import annotations

import base64
import math
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pyarrow as pa

from cpdi_contracts import (
    AnalyticalQueryRequest,
    AnalyticalQueryResponse,
    ApprovedView,
    ContractViolation,
    DependencyUnavailable,
    EvidenceRef,
    HashRef,
    JsonValue,
    PolicyRejected,
    QueryColumn,
    QueryLimits,
    ReadContext,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_query.models import (
    ApprovedQueryRegistry,
    QueryAuditSink,
    QueryExecutor,
    validate_approved_parameter,
)
from cpdi_query.policy import SqlPolicy, assert_runtime_safe


def _json_value(value: Any) -> JsonValue:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ContractViolation(
                "Query result contains a non-finite number.",
                code="QUERY_RESULT_VALUE_INVALID",
            )
        return value
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    return str(value)


class QueryResultHasher:
    def hash(
        self,
        columns: Sequence[QueryColumn],
        rows: Iterable[Sequence[JsonValue]],
    ) -> HashRef:
        payload = {
            "columns": [column.model_dump(mode="json") for column in columns],
            "rows": [list(row) for row in rows],
        }
        return HashRef(hex_digest=canonical_json_hash(payload))


class RecordingQueryAuditSink:
    def __init__(self) -> None:
        self.events: list[dict[str, JsonValue]] = []

    def record(self, event: Mapping[str, JsonValue]) -> None:
        self.events.append(dict(event))


class LakeQueryExecutor:
    """Execute only through P06; P17 never opens DuckDB itself."""

    def __init__(self, reader_factory: Any) -> None:
        self._reader_factory = reader_factory

    def execute(
        self,
        sql: str,
        parameters: Sequence[object],
        limits: QueryLimits,
        context: ReadContext,
    ) -> pa.Table:
        try:
            assert_runtime_safe(sql)
        except ValueError:
            raise PolicyRejected(
                "Analytical query failed the execution-layer safety check.",
                code="RUNTIME_SQL_POLICY_REJECTED",
            ) from None
        try:
            with self._reader_factory.open(context, purpose="query") as reader:
                return reader.execute_arrow_bounded(
                    sql,
                    parameters,
                    timeout_seconds=limits.timeout_seconds,
                )
        except ContractViolation:
            raise
        except Exception:
            raise DependencyUnavailable(
                "Analytical query execution failed.", code="QUERY_EXECUTION_FAILED"
            ) from None


def _identifier(id_factory: Any | None) -> str:
    if id_factory is None:
        return str(uuid4())
    if callable(id_factory):
        return str(id_factory())
    if hasattr(id_factory, "new_uuid"):
        return str(id_factory.new_uuid())
    if hasattr(id_factory, "new"):
        return str(id_factory.new("query_execution"))
    raise TypeError("id_factory must be callable or expose new_uuid()/new()")


class QueryService:
    def __init__(
        self,
        *,
        policy: SqlPolicy,
        executor: QueryExecutor,
        approved_views: Sequence[ApprovedView],
        audit_sink: QueryAuditSink,
        role_resolver: Callable[[ReadContext], Sequence[str]] | None = None,
        id_factory: Any | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        result_hasher: QueryResultHasher | None = None,
    ) -> None:
        self._policy = policy
        self._executor = executor
        self._views = tuple(approved_views)
        self._audit = audit_sink
        self._role_resolver = role_resolver or (
            lambda context: () if context.principal_id is None else (context.principal_id,)
        )
        self._id_factory = id_factory
        self._monotonic = monotonic
        self._hasher = result_hasher or QueryResultHasher()

    def _allowed_views(
        self, context: ReadContext, constraint: set[str] | None
    ) -> tuple[ApprovedView, ...]:
        roles = set(self._role_resolver(context))
        return tuple(
            view
            for view in self._views
            if roles.intersection(view.allowed_roles)
            and (constraint is None or view.view_name in constraint)
        )

    def _audit_event(
        self,
        *,
        context: ReadContext,
        status: str,
        request_fingerprint: str,
        query_hash: str | None,
        referenced_objects: Sequence[str],
        duration_ms: int,
        row_count: int | None,
        truncated: bool | None,
        safe_error_code: str | None,
        query_execution_id: str | None,
    ) -> None:
        event: dict[str, JsonValue] = {
            "event_type": "analytical_query",
            "status": status,
            "trace_id": str(context.trace_id),
            "principal_id": context.principal_id,
            "tenant_id": context.tenant_id,
            "purpose_code": context.purpose_code,
            "request_fingerprint": request_fingerprint,
            "query_hash": query_hash,
            "referenced_objects": list(referenced_objects),
            "duration_ms": duration_ms,
            "row_count": row_count,
            "truncated": truncated,
            "safe_error_code": safe_error_code,
            "query_execution_id": query_execution_id,
        }
        try:
            self._audit.record(event)
        except Exception:
            raise DependencyUnavailable(
                "Analytical query audit recording failed.",
                code="QUERY_AUDIT_UNAVAILABLE",
            ) from None

    def _execute(
        self,
        request: AnalyticalQueryRequest,
        context: ReadContext,
        *,
        view_constraint: set[str] | None = None,
    ) -> AnalyticalQueryResponse:
        started = self._monotonic()
        request_fingerprint = canonical_json_hash(
            {
                "sql_sha256": canonical_json_hash(request.sql),
                "parameter_names": sorted(request.parameters),
                "limits": request.limits.model_dump(mode="json"),
            }
        )
        compiled = self._policy.compile(
            request,
            self._allowed_views(context, view_constraint),
        )
        if not compiled.decision.allowed:
            duration_ms = max(0, int((self._monotonic() - started) * 1000))
            code = compiled.decision.rejection_codes[0]
            self._audit_event(
                context=context,
                status="rejected",
                request_fingerprint=request_fingerprint,
                query_hash=None,
                referenced_objects=compiled.decision.referenced_objects,
                duration_ms=duration_ms,
                row_count=None,
                truncated=None,
                safe_error_code=code,
                query_execution_id=None,
            )
            raise PolicyRejected("Analytical query was rejected by policy.", code=code)

        if compiled.decision.query_hash is None:
            raise ContractViolation(
                "Allowed query is missing its deterministic hash.",
                code="QUERY_POLICY_DECISION_INVALID",
            )
        execution_id = _identifier(self._id_factory)
        try:
            table = self._executor.execute(
                compiled.sql,
                compiled.bound_parameters,
                request.limits,
                context,
            )
            columns = [
                QueryColumn(name=field.name, logical_type=str(field.type)) for field in table.schema
            ]
            rows: list[list[JsonValue]] = []
            truncated = table.num_rows > request.limits.max_rows
            for raw in table.slice(0, request.limits.max_rows).to_pylist():
                row = [_json_value(raw[column.name]) for column in columns]
                candidate = [*rows, row]
                size = len(canonical_json_dumps(candidate).encode("utf-8"))
                if size > request.limits.max_result_bytes:
                    truncated = True
                    break
                rows.append(row)
            result_hash = self._hasher.hash(columns, rows)
            duration_ms = max(0, int((self._monotonic() - started) * 1000))
            evidence = [
                EvidenceRef(
                    evidence_id=f"evidence_query_{execution_id}",
                    evidence_type="query_execution",
                    object_id=execution_id,
                    label="Bounded analytical query execution",
                    access_class="authorized",
                    as_of=context.as_of,
                )
            ]
            response = AnalyticalQueryResponse(
                query_execution_id=execution_id,
                query_hash=compiled.decision.query_hash,
                columns=columns,
                rows=rows,
                row_count=len(rows),
                truncated=truncated,
                result_hash=result_hash,
                evidence=evidence,
                duration_ms=duration_ms,
                warnings=["RESULT_TRUNCATED"] if truncated else [],
            )
            self._audit_event(
                context=context,
                status="succeeded",
                request_fingerprint=request_fingerprint,
                query_hash=compiled.decision.query_hash.hex_digest,
                referenced_objects=compiled.decision.referenced_objects,
                duration_ms=duration_ms,
                row_count=response.row_count,
                truncated=response.truncated,
                safe_error_code=None,
                query_execution_id=execution_id,
            )
            return response
        except ContractViolation as error:
            duration_ms = max(0, int((self._monotonic() - started) * 1000))
            self._audit_event(
                context=context,
                status="failed",
                request_fingerprint=request_fingerprint,
                query_hash=compiled.decision.query_hash.hex_digest,
                referenced_objects=compiled.decision.referenced_objects,
                duration_ms=duration_ms,
                row_count=None,
                truncated=None,
                safe_error_code=error.to_error_detail().code,
                query_execution_id=execution_id,
            )
            raise
        except Exception:
            duration_ms = max(0, int((self._monotonic() - started) * 1000))
            self._audit_event(
                context=context,
                status="failed",
                request_fingerprint=request_fingerprint,
                query_hash=compiled.decision.query_hash.hex_digest,
                referenced_objects=compiled.decision.referenced_objects,
                duration_ms=duration_ms,
                row_count=None,
                truncated=None,
                safe_error_code="QUERY_EXECUTION_FAILED",
                query_execution_id=execution_id,
            )
            raise DependencyUnavailable(
                "Analytical query execution failed.", code="QUERY_EXECUTION_FAILED"
            ) from None

    def execute(
        self, request: AnalyticalQueryRequest, context: ReadContext
    ) -> AnalyticalQueryResponse:
        return self._execute(request, context)


class ApprovedQueryService:
    def __init__(self, registry: ApprovedQueryRegistry, query_service: QueryService) -> None:
        self._registry = registry
        self._query_service = query_service

    def execute_by_id(
        self,
        approved_query_id: str,
        parameters: Mapping[str, JsonValue],
        context: ReadContext,
    ) -> AnalyticalQueryResponse:
        definition = self._registry.get(approved_query_id)
        if definition.approval_status != "approved":
            raise PolicyRejected(
                "Approved analytical query is not active.", code="APPROVED_QUERY_RETIRED"
            )
        expected = {parameter.name: parameter for parameter in definition.parameters}
        unknown = set(parameters) - set(expected)
        missing = {
            name
            for name, parameter in expected.items()
            if parameter.required and name not in parameters
        }
        if unknown or missing:
            raise PolicyRejected(
                "Approved query parameters do not match the closed schema.",
                code="APPROVED_QUERY_PARAMETER_SET_MISMATCH",
            )
        validated: dict[str, JsonValue] = {}
        try:
            for name, parameter in expected.items():
                if name in parameters:
                    validated[name] = validate_approved_parameter(parameter, parameters[name])  # type: ignore[assignment]
                elif not parameter.required:
                    validated[name] = None
        except (TypeError, ValueError):
            raise PolicyRejected(
                "Approved query parameter has the wrong type.",
                code="APPROVED_QUERY_PARAMETER_TYPE_MISMATCH",
            ) from None
        request = AnalyticalQueryRequest(
            sql=definition.sql,
            parameters=validated,
            limits=definition.limits,
        )
        return self._query_service._execute(
            request,
            context,
            view_constraint=set(definition.allowed_view_names),
        )


__all__ = [
    "ApprovedQueryService",
    "LakeQueryExecutor",
    "QueryResultHasher",
    "QueryService",
    "RecordingQueryAuditSink",
]
