"""Deterministic P21 orchestration test services."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from cpdi_contracts import (
    CursorPage,
    HashRef,
    ReportRequest,
    ReportRequestState,
    canonical_json_hash,
)
from cpdi_orchestration.models import IngestionServices, OrchestrationResources


@dataclass
class StageService:
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    next_cursor: str | None = None

    def run_stage(self, stage: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((stage, payload))
        return {"stage": stage, "ok": True}

    def poll_orchestration(
        self, cursor: str | None, limit: int
    ) -> tuple[list[dict[str, Any]], str | None]:
        assert limit == 25
        return self.events, self.next_cursor or cursor


@dataclass
class PendingReports:
    items: list[ReportRequestState] = field(default_factory=list)
    next_cursor: str | None = None
    calls: list[Any] = field(default_factory=list)

    def list_pending(self, request: Any, context: Any) -> CursorPage[ReportRequestState]:
        self.calls.append((request, context))
        return CursorPage[ReportRequestState](items=self.items, next_cursor=self.next_cursor)

    def get_request(self, report_id: str, context: Any) -> ReportRequest:
        del context
        state = next(item for item in self.items if str(item.report_id) == report_id)
        return ReportRequest(
            report_id=state.report_id,
            template_code=state.template_code,
            template_version=state.template_version,
            tenant_id=state.tenant_id,
            requested_by=state.requested_by,
            locale="es-CO",
            parameters={"department_code": "11"},
            idempotency_key="report-sensor-fixture-001",
        )

    def get_state(self, report_id: str, context: Any) -> ReportRequestState:
        del context
        return next(item for item in self.items if str(item.report_id) == report_id)


@pytest.fixture
def services() -> dict[str, Any]:
    stage = StageService()
    pending = PendingReports()
    ingestion = IngestionServices(
        http=stage,
        host_policies=stage,
        raw_preservation=stage,
        discovery=stage,
        snapshots=stage,
        reconciler=stage,
        dlt=stage,
    )
    resources = OrchestrationResources(
        object_store=stage,
        catalog_state=stage,
        pending_reports=pending,
        report_callbacks=stage,
        lake_reader_factory=stage,
        lake_commit=stage,
        lake_migrations=stage,
        ingestion=ingestion,
        parsers=stage,
        quality=stage,
        geography=stage,
        metrics=stage,
        search_builder=stage,
        reports=stage,
        logger=stage,
    )
    return {"stage": stage, "pending": pending, "resources": resources}


@pytest.fixture
def report_state() -> ReportRequestState:
    now = datetime(2026, 8, 27, 12, tzinfo=UTC)
    return ReportRequestState(
        report_id="report-001",
        tenant_id="tenant-001",
        requested_by="analyst-001",
        template_code="decision-brief",
        template_version=1,
        parameters_hash=HashRef(hex_digest=canonical_json_hash({"department_code": "11"})),
        status="pending",
        created_at=now,
        updated_at=now,
        version=0,
    )


@pytest.fixture
def callback_secret(tmp_path: Path) -> Path:
    path = tmp_path / "callback.secret"
    path.write_bytes(b"p21-test-callback-secret-is-at-least-32-bytes")
    return path
