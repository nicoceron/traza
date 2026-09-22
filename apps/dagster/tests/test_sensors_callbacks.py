"""Safe tags, durable sensor cursors, and signed callback tests."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

import dagster as dg
from cpdi_api import CallbackSigner
from cpdi_contracts import DependencyUnavailable, ReportRunningCallback, canonical_json_hash
from cpdi_orchestration.callbacks import SignedReportStateCallbackClient
from cpdi_orchestration.definitions import build_definitions
from cpdi_orchestration.models import REQUIRED_RUN_TAGS
from cpdi_orchestration.sensors import safe_run_tags


def _running_callback() -> ReportRunningCallback:
    return ReportRunningCallback(
        report_id="report-001",
        dagster_run_id="run-001",
        idempotency_key="report-running-001",
        occurred_at=datetime(2026, 8, 27, 12, tzinfo=UTC),
    )


def test_safe_run_tags_emit_exact_allowlist() -> None:
    tags = safe_run_tags(package_id="P21", trace_id="trace")
    assert tuple(tags) == REQUIRED_RUN_TAGS
    assert tags["cpdi/package_id"] == "P21"
    assert tags["cpdi/asset_id"] == "unset"


def test_safe_run_tags_reject_unknown_and_raw_idempotency() -> None:
    with pytest.raises(ValueError, match="RUN_TAG_NOT_APPROVED"):
        safe_run_tags(unexpected="not-allowed")
    with pytest.raises(ValueError, match="RAW_IDEMPOTENCY_TAG_FORBIDDEN"):
        safe_run_tags(idempotency_key_hash="raw-secret-key")


def test_report_sensor_launches_from_durable_request(
    services: dict[str, Any], report_state: Any
) -> None:
    services["pending"].items = [report_state]
    services["pending"].next_cursor = "cursor-2"
    definitions = build_definitions(services["resources"])
    sensor = definitions.resolve_sensor_def("report_request_sensor")
    context = dg.build_sensor_context(
        resources={"cpdi": services["resources"]}, definitions=definitions, cursor="cursor-1"
    )
    tick = sensor.evaluate_tick(context)
    assert len(tick.run_requests) == 1
    request = tick.run_requests[0]
    request_hash = canonical_json_hash(
        {
            "locale": "es-CO",
            "parameters": {"department_code": "11"},
            "report_id": "report-001",
            "requested_by": "analyst-001",
            "template_code": "decision-brief",
            "template_version": 1,
            "tenant_id": "tenant-001",
        }
    )
    assert request.run_key == canonical_json_hash(["report-001", request_hash])
    assert request.tags["cpdi/report_id"] == "report-001"
    assert context.cursor == "cursor-2"
    request_page, read_context = services["pending"].calls[0]
    assert request_page.cursor == "cursor-1"
    assert read_context.purpose_code == "report_orchestration"


def test_report_sensor_skips_when_queue_is_empty(services: dict[str, Any]) -> None:
    definitions = build_definitions(services["resources"])
    sensor = definitions.resolve_sensor_def("report_request_sensor")
    context = dg.build_sensor_context(resources={"cpdi": services["resources"]})
    tick = sensor.evaluate_tick(context)
    assert tick.skip_message == "NO_PENDING_REPORT_REQUESTS"
    assert not tick.run_requests


def test_projection_sensor_projects_source_lineage_and_contract_tags(
    services: dict[str, Any],
) -> None:
    services["stage"].events = [
        {
            "event_id": "event-1",
            "kind": "stale_asset",
            "source_system_id": "dane-sipsa-rest",
            "asset_id": "asset-1",
            "revision_id": "revision-1",
            "table_contract_id": "cpdi.silver.sipsa_price_availability_trends.v1",
            "source_revision_ids": ["revision-1"],
            "partition_values": {
                "source_dataset_id": "pfdp-zks5",
                "statement_date": "2024-12-31",
            },
        }
    ]
    definitions = build_definitions(services["resources"])
    sensor = definitions.resolve_sensor_def("stale_asset_sensor")
    context = dg.build_sensor_context(resources={"cpdi": services["resources"]})
    tick = sensor.evaluate_tick(context)
    assert len(tick.run_requests) == 1
    tags = tick.run_requests[0].tags
    assert tags["cpdi/source_system_id"] == "dane-sipsa-rest"
    assert tags["cpdi/asset_id"] == "asset-1"
    assert tags["cpdi/revision_id"] == "revision-1"
    assert tags["cpdi/table_contract_id"] == "cpdi.silver.sipsa_price_availability_trends.v1"
    assert json.loads(tags["cpdi/source_revision_ids_json"]) == ["revision-1"]
    assert json.loads(tags["cpdi/partition_values_json"]) == {
        "source_dataset_id": "pfdp-zks5",
        "statement_date": "2024-12-31",
    }


@pytest.mark.parametrize("sensor_name", ["stale_asset_sensor", "reconciliation_sensor"])
def test_projection_sensors_emit_hashed_run_requests(
    sensor_name: str, services: dict[str, Any]
) -> None:
    services["stage"].events = [
        {
            "id": "event-1",
            "kind": sensor_name,
            "source_system_id": "dane-sipsa-rest",
            "asset_id": "asset-1",
            "revision_id": "revision-1",
            "table_contract_id": "cpdi.silver.sipsa_price_availability_trends.v1",
        }
    ]
    services["stage"].next_cursor = "event-2"
    definitions = build_definitions(services["resources"])
    sensor = definitions.resolve_sensor_def(sensor_name)
    context = dg.build_sensor_context(resources={"cpdi": services["resources"]}, cursor="event-1")
    tick = sensor.evaluate_tick(context)
    assert len(tick.run_requests) == 1
    assert len(tick.run_requests[0].run_key) == 64
    assert tick.run_requests[0].tags["cpdi/idempotency_key_hash"] == tick.run_requests[0].run_key
    assert context.cursor == "event-2"


def test_callback_is_canonical_and_signature_bound(callback_secret: Any) -> None:
    observed: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observed["request"] = request
        return httpx.Response(204)

    async def run() -> ReportRunningCallback:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = SignedReportStateCallbackClient(
                "http://api:8000", callback_secret, client=http
            )
            payload = _running_callback()
            await client.mark_running(payload, object())
            return payload

    payload = asyncio.run(run())
    request = observed["request"]
    path = "/internal/v1/reports/report-001:running"
    assert request.url.path == path
    assert request.content.endswith(b"\n")
    assert json.loads(request.content) == payload.model_dump(mode="json")
    CallbackSigner.from_file(callback_secret).verify(
        request.headers["X-CPDI-Internal-Signature"],
        "run-001",
        "POST",
        path,
        request.content,
    )


def test_callback_retries_retryable_status(callback_secret: Any) -> None:
    attempts = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(503 if attempts < 3 else 204)

    async def sleeper(delay: float) -> None:
        sleeps.append(delay)

    async def run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = SignedReportStateCallbackClient(
                "http://127.0.0.1:8000",
                callback_secret,
                client=http,
                sleeper=sleeper,
            )
            await client.mark_running(
                _running_callback(),
                object(),
            )

    asyncio.run(run())
    assert attempts == 3
    assert sleeps == [1, 2]


def test_callback_does_not_retry_permanent_rejection(callback_secret: Any) -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(403)

    async def run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = SignedReportStateCallbackClient(
                "http://localhost", callback_secret, client=http
            )
            await client.mark_running(
                _running_callback(),
                object(),
            )

    with pytest.raises(DependencyUnavailable) as raised:
        asyncio.run(run())
    assert raised.value.to_error_detail().code == "CALLBACK_REJECTED"
    assert attempts == 1


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost.evil.example",
        "https://api.evil.example",
        "http://127.0.0.1.evil.example",
        "file:///tmp/socket",
        "http://localhost/path?secret=value",
    ],
)
def test_callback_rejects_non_private_or_ambiguous_url(url: str, callback_secret: Any) -> None:
    with pytest.raises(ValueError, match="CALLBACK_BASE_URL_NOT_PRIVATE"):
        SignedReportStateCallbackClient(url, callback_secret)


def test_scheduled_callbacks_bind_opaque_ticket_and_result(callback_secret):
    from cpdi_contracts.repeated_work import ScheduledExecuteRequest, ScheduledPollRequest

    observed = []

    def handler(request):
        run_id = request.headers["X-CPDI-Run-Id"]
        CallbackSigner.from_file(callback_secret).verify(
            request.headers["X-CPDI-Internal-Signature"],
            run_id,
            request.method,
            request.url.path,
            request.content,
        )
        body = json.loads(request.content)
        observed.append((request.url.path, body, run_id))
        if request.url.path.endswith(":due"):
            return httpx.Response(
                200,
                json={
                    "items": [{"dispatch_id": "dispatch_12345678", "attempt": 0}],
                    "next_cursor": None,
                },
            )
        return httpx.Response(200, json={"dispatch_id": body["dispatch_id"], "state": "completed"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = SignedReportStateCallbackClient(
                "http://api:8001", callback_secret, client=http
            )
            page = await client.repeated_due(ScheduledPollRequest(), "poll-run")
            return await client.repeated_execute(
                ScheduledExecuteRequest(dispatch_id=page.items[0].dispatch_id, attempt=1),
                "actual-dagster-run",
            )

    result = asyncio.run(run())
    assert result.state == "completed"
    assert observed[1] == (
        "/internal/v1/repeated-work:execute",
        {"dispatch_id": "dispatch_12345678", "attempt": 1},
        "actual-dagster-run",
    )
