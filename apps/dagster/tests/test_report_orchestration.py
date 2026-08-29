from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest

from cpdi_contracts import (
    HashRef,
    PolicyRejected,
    ReadContext,
    ReportRequest,
    ReportRequestState,
    ReportResult,
    RunContext,
    canonical_json_hash,
)
from cpdi_orchestration.runtime import RuntimeStageRunner

NOW = datetime(2026, 8, 27, 15, tzinfo=UTC)


def _request() -> ReportRequest:
    return ReportRequest(
        report_id="report-orchestration-001",
        template_code="decision-brief",
        template_version=1,
        tenant_id="tenant-a",
        requested_by="analyst-a",
        parameters={"department_code": "11"},
        idempotency_key="report-request-001",
    )


def _state(request: ReportRequest, *, result: ReportResult | None = None) -> ReportRequestState:
    return ReportRequestState(
        report_id=request.report_id,
        tenant_id=request.tenant_id,
        requested_by=request.requested_by,
        template_code=request.template_code,
        template_version=request.template_version,
        parameters_hash=HashRef(hex_digest=canonical_json_hash(request.parameters)),
        status="ready_for_review" if result else "pending",
        result=result,
        created_at=NOW,
        updated_at=NOW,
        version=1 if result else 0,
    )


def _result(request: ReportRequest) -> ReportResult:
    return ReportResult(
        report_id=request.report_id,
        status="ready_for_review",
        input_hash=HashRef(hex_digest="1" * 64),
        artifacts=[],
        warnings=[],
        completed_at=NOW,
    )


@dataclass
class _RequestReader:
    request: ReportRequest
    state: ReportRequestState
    read_context: ReadContext = field(
        default_factory=lambda: ReadContext(
            trace_id="request-reader",
            principal_id="report-callback",
            purpose_code="report_orchestration",
        )
    )

    def get_request(self, report_id: str, context: ReadContext) -> ReportRequest:
        assert report_id == self.request.report_id
        assert context == self.read_context
        return self.request

    def get_state(self, report_id: str, context: ReadContext) -> ReportRequestState:
        assert report_id == self.request.report_id
        assert context == self.read_context
        return self.state


@dataclass
class _Callbacks:
    events: list[tuple[str, Any]] = field(default_factory=list)

    async def mark_running(self, payload: Any, context: Any) -> None:
        del context
        self.events.append(("running", payload))

    async def complete(self, payload: Any, context: Any) -> None:
        del context
        self.events.append(("complete", payload))

    async def fail(self, payload: Any, context: Any) -> None:
        del context
        self.events.append(("fail", payload))


class _Execution:
    def __init__(self, result: ReportResult | None = None, error: Exception | None = None) -> None:
        self.result = result
        self.error = error
        self.calls: list[tuple[ReportRequest, ReadContext, RunContext]] = []

    def execute(self, request: ReportRequest, context: ReadContext, run_context: RunContext):
        self.calls.append((request, context, run_context))
        if self.error is not None:
            raise self.error
        assert self.result is not None
        return self.result


def _runner(
    request: ReportRequest,
    state: ReportRequestState,
    execution: _Execution,
    callbacks: _Callbacks,
) -> RuntimeStageRunner:
    runner = object.__new__(RuntimeStageRunner)
    runner.report_execution = execution
    runner.report_request_reader = _RequestReader(request, state)
    runner.report_callbacks = callbacks
    return runner


def _run_context() -> RunContext:
    return RunContext(
        trace_id="report-run-trace",
        pipeline_run_id="dagster-report-run-001",
        package_id="P21",
        idempotency_key="dagster-report-run-001",
        requested_by="dagster",
    )


def test_report_stage_callbacks_are_ordered_and_typed() -> None:
    request = _request()
    result = _result(request)
    callbacks = _Callbacks()
    execution = _Execution(result=result)
    runner = _runner(request, _state(request), execution, callbacks)

    actual = runner.run_stage(
        "reports/artifacts",
        {"report_id": request.report_id, "run_context": _run_context()},
    )

    assert actual == result
    assert [name for name, _payload in callbacks.events] == ["running", "complete"]
    assert execution.calls[0][1].tenant_id == "tenant-a"
    assert execution.calls[0][1].roles == ["internal_service"]
    assert execution.calls[0][2].requested_by == "analyst-a"
    assert callbacks.events[0][1].report_id == request.report_id
    assert callbacks.events[1][1].result == result


def test_report_stage_sends_safe_failure_callback_and_never_completes() -> None:
    request = _request()
    callbacks = _Callbacks()
    execution = _Execution(error=PolicyRejected("missing evidence", code="EVIDENCE_MISSING"))
    runner = _runner(request, _state(request), execution, callbacks)

    with pytest.raises(PolicyRejected, match="missing evidence"):
        runner.run_stage(
            "reports/artifacts",
            {"report_id": request.report_id, "run_context": _run_context()},
        )

    assert [name for name, _payload in callbacks.events] == ["running", "fail"]
    assert callbacks.events[1][1].safe_error_code == "EVIDENCE_MISSING"


def test_report_stage_replays_completed_result_without_callbacks() -> None:
    request = _request()
    result = _result(request)
    callbacks = _Callbacks()
    execution = _Execution(result=result)
    runner = _runner(request, _state(request, result=result), execution, callbacks)

    actual = runner.run_stage(
        "reports/artifacts",
        {"report_id": request.report_id, "run_context": _run_context()},
    )

    assert actual == result
    assert not callbacks.events
    assert not execution.calls
