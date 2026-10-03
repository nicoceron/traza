"""Production P18 composition over the approved P17 query boundary."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cpdi_contracts import (
    DependencyUnavailable,
    EvidenceRef,
    JsonValue,
    PolicyRejected,
    ReadContext,
    canonical_json_dumps,
)
from cpdi_object_store import ObjectStore
from cpdi_query import (
    ApprovedQueryService,
    LakeQueryExecutor,
    ProductionApprovedQueryRegistry,
    QueryService,
    SqlPolicy,
    production_approved_query_registry,
    production_curated_views,
    production_report_views,
)
from cpdi_reports.defaults import default_report_registry
from cpdi_reports.models import EvidenceResolver
from cpdi_reports.renderer import JinjaReportRenderer, PdfRenderer
from cpdi_reports.service import (
    ClaimVerifier,
    ReportArtifactService,
    ReportExecutionService,
    ReportInputBuilder,
)

_MAX_AUDIT_SCAN_BYTES = 16 * 1024 * 1024
_FORBIDDEN_AUDIT_KEYS = frozenset({"sql", "parameters", "rows", "values", "result", "result_rows"})


class DurableQueryAuditSink:
    """Append only redacted P17 query receipts to a durable local ledger."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()

    def record(self, event: Mapping[str, JsonValue]) -> None:
        if not isinstance(event, Mapping) or _FORBIDDEN_AUDIT_KEYS.intersection(event):
            raise DependencyUnavailable(
                "Query audit attempted to persist raw execution data.",
                code="QUERY_AUDIT_RAW_DATA_FORBIDDEN",
            )
        try:
            payload = canonical_json_dumps(dict(event)).encode("utf-8") + b"\n"
        except (TypeError, ValueError):
            raise DependencyUnavailable(
                "Query audit receipt is not canonical JSON.", code="QUERY_AUDIT_INVALID"
            ) from None
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            if self._path.is_symlink():
                raise DependencyUnavailable(
                    "Query audit ledger is a symbolic link.", code="QUERY_AUDIT_PATH_INVALID"
                )
            try:
                descriptor = os.open(
                    self._path,
                    os.O_APPEND | os.O_CREAT | os.O_WRONLY,
                    0o600,
                )
                try:
                    view = memoryview(payload)
                    while view:
                        view = view[os.write(descriptor, view) :]
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
            except OSError:
                raise DependencyUnavailable(
                    "Query audit ledger could not be persisted.", code="QUERY_AUDIT_UNAVAILABLE"
                ) from None


class DurableQueryEvidenceResolver(EvidenceResolver):
    """Resolve only successful report-query executions in the durable ledger."""

    def __init__(self, path: Path, *, max_scan_bytes: int = _MAX_AUDIT_SCAN_BYTES) -> None:
        if max_scan_bytes < 1024 or max_scan_bytes > 128 * 1024 * 1024:
            raise ValueError("QUERY_AUDIT_SCAN_LIMIT_INVALID")
        self._path = Path(path)
        self._max_scan_bytes = max_scan_bytes

    def resolve(self, evidence: EvidenceRef, context: ReadContext) -> bool:
        execution_id = str(evidence.object_id)
        if (
            evidence.evidence_type != "query_execution"
            or str(evidence.evidence_id) != f"evidence_query_{execution_id}"
            or not execution_id
            or context.tenant_id is None
            or context.principal_id is None
        ):
            return False
        try:
            descriptor = self._path.stat()
            if self._path.is_symlink() or not self._path.is_file() or descriptor.st_size <= 0:
                return False
            with self._path.open("rb") as stream:
                offset = max(0, descriptor.st_size - self._max_scan_bytes)
                stream.seek(offset)
                if offset:
                    stream.readline()
                lines = stream.readlines()
        except OSError:
            return False
        for raw in reversed(lines):
            try:
                event = json.loads(raw)
            except (UnicodeDecodeError, TypeError, ValueError, json.JSONDecodeError):
                continue
            if (
                isinstance(event, dict)
                and event.get("event_type") == "analytical_query"
                and event.get("status") == "succeeded"
                and event.get("purpose_code") == "report_generation"
                and event.get("query_execution_id") == execution_id
                and event.get("tenant_id") == context.tenant_id
                and event.get("principal_id") == context.principal_id
            ):
                return True
        return False


class _ProductionApprovedQueryPort:
    """Expose P17 report coverage before allowing P18 to execute a query."""

    def __init__(
        self,
        registry: ProductionApprovedQueryRegistry,
        query_service: ApprovedQueryService,
    ) -> None:
        self._registry = registry
        self._query_service = query_service

    def execute_by_id(
        self,
        approved_query_id: str,
        parameters: Mapping[str, JsonValue],
        context: ReadContext,
    ) -> Any:
        try:
            coverage = self._registry.get_report_query_coverage(approved_query_id)
        except KeyError:
            raise PolicyRejected(
                "Report query has no registered P17 coverage.",
                code="REPORT_QUERY_COVERAGE_MISSING",
            ) from None
        if coverage.status != "registered" or coverage.approved_query_id is None:
            raise DependencyUnavailable(
                coverage.blocker or "Report query is unavailable from its source contract.",
                code=coverage.blocker_code or "REPORT_QUERY_UNAVAILABLE",
            )
        return self._query_service.execute_by_id(approved_query_id, parameters, context)


@dataclass(frozen=True, slots=True)
class ProductionReportRuntime:
    """The complete P17/P18 report execution composition."""

    execution: ReportExecutionService
    artifacts: ReportArtifactService
    evidence: DurableQueryEvidenceResolver
    audit: DurableQueryAuditSink


def build_production_report_runtime(
    *,
    reader_factory: Any,
    object_store: ObjectStore,
    workspace: Path,
    audit_path: Path,
    clock: Any,
    id_factory: Any | None = None,
    publication=None,
) -> ProductionReportRuntime:
    """Compose P18 using only P17 approved queries and durable receipts."""

    registry = production_approved_query_registry()
    audit = DurableQueryAuditSink(audit_path)
    query_service = QueryService(
        policy=SqlPolicy(),
        executor=LakeQueryExecutor(reader_factory),
        approved_views=(*production_curated_views(), *production_report_views()),
        audit_sink=audit,
        role_resolver=lambda context: tuple(context.roles) or ("internal_service",),
        id_factory=id_factory,
    )
    approved_queries = _ProductionApprovedQueryPort(
        registry,
        ApprovedQueryService(registry.query_registry, query_service),
    )
    evidence = DurableQueryEvidenceResolver(audit_path)
    verifier = ClaimVerifier(evidence)
    artifacts = ReportArtifactService(
        object_store,
        verifier,
        clock=clock,
        workspace=workspace,
        publication=publication,
    )
    templates = default_report_registry()
    execution = ReportExecutionService(
        registry=templates,
        input_builder=ReportInputBuilder(templates, approved_queries, clock=clock),
        verifier=verifier,
        html_renderer=JinjaReportRenderer(),
        pdf_renderer=PdfRenderer(),
        artifacts=artifacts,
        workspace=workspace,
    )
    return ProductionReportRuntime(
        execution=execution,
        artifacts=artifacts,
        evidence=evidence,
        audit=audit,
    )


__all__ = [
    "DurableQueryAuditSink",
    "DurableQueryEvidenceResolver",
    "ProductionReportRuntime",
    "build_production_report_runtime",
]
