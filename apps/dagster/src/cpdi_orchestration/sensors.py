"""Durable cursor sensors and safe run-tag construction."""

from __future__ import annotations

from typing import Any

import dagster as dg
from cpdi_contracts import CursorPageRequest, ReadContext, canonical_json_hash
from cpdi_orchestration.models import REQUIRED_RUN_TAGS


def safe_run_tags(**values: str | None) -> dict[str, str]:
    tags = {key: "unset" for key in REQUIRED_RUN_TAGS}
    for name, value in values.items():
        key = f"cpdi/{name}"
        if key not in tags:
            raise ValueError(f"RUN_TAG_NOT_APPROVED:{key}")
        tags[key] = value or "unset"
    raw = tags["cpdi/idempotency_key_hash"]
    if raw != "unset" and (len(raw) != 64 or any(ch not in "0123456789abcdef" for ch in raw)):
        raise ValueError("RAW_IDEMPOTENCY_TAG_FORBIDDEN")
    return tags


def _pending_context(context: dg.SensorEvaluationContext) -> ReadContext:
    return ReadContext(
        trace_id=f"report-sensor-{context.cursor or 'start'}",
        principal_id="report-sensor",
        tenant_id=None,
        purpose_code="report_orchestration",
    )


def build_report_sensor(render_report_job: Any) -> dg.SensorDefinition:
    @dg.sensor(
        name="report_request_sensor",
        job=render_report_job,
        minimum_interval_seconds=30,
        default_status=dg.DefaultSensorStatus.STOPPED,
        required_resource_keys={"cpdi"},
    )
    def report_request_sensor(context: dg.SensorEvaluationContext):
        resources = context.resources.cpdi
        read_context = _pending_context(context)
        page = resources.pending_reports.list_pending(
            CursorPageRequest(limit=25, cursor=context.cursor), read_context
        )
        if not page.items:
            return dg.SkipReason("NO_PENDING_REPORT_REQUESTS")
        requests = []
        for item in page.items:
            request_hash = item.parameters_hash.hex_digest
            run_key = canonical_json_hash([str(item.report_id), request_hash])
            requests.append(
                dg.RunRequest(
                    run_key=run_key,
                    tags=safe_run_tags(
                        package_id="P21",
                        trace_id=str(read_context.trace_id),
                        request_id=f"report-{item.report_id}",
                        report_id=str(item.report_id),
                        idempotency_key_hash=request_hash,
                    ),
                )
            )
        context.update_cursor(page.next_cursor or context.cursor or "complete")
        return requests

    return report_request_sensor


def build_projection_sensor(name: str, service_path: str, job: Any) -> dg.SensorDefinition:
    @dg.sensor(
        name=name,
        job=job,
        minimum_interval_seconds=60,
        default_status=dg.DefaultSensorStatus.STOPPED,
        required_resource_keys={"cpdi"},
    )
    def projection_sensor(context: dg.SensorEvaluationContext):
        service: Any = context.resources.cpdi
        for part in service_path.split("."):
            service = getattr(service, part)
        poll = getattr(service, "poll_orchestration", None)
        if not callable(poll):
            return dg.SkipReason("POLL_SERVICE_NOT_CONFIGURED")
        events, next_cursor = poll(context.cursor, 25)
        requests = []
        for event in events:
            event_hash = canonical_json_hash(event)
            requests.append(
                dg.RunRequest(
                    run_key=event_hash,
                    tags=safe_run_tags(
                        package_id="P21",
                        trace_id=f"sensor-{event_hash[:24]}",
                        request_id=f"sensor-{event_hash[:24]}",
                        idempotency_key_hash=event_hash,
                    ),
                )
            )
        if next_cursor is not None:
            context.update_cursor(str(next_cursor))
        return requests or dg.SkipReason("NO_SENSOR_WORK")

    return projection_sensor


__all__ = ["build_projection_sensor", "build_report_sensor", "safe_run_tags"]
