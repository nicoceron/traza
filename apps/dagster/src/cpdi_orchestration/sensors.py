"""Durable cursor sensors and safe run-tag construction."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import dagster as dg
from cpdi_contracts import (
    ContractViolation,
    CursorPageRequest,
    ReadContext,
    ReportRequest,
    ReportRequestState,
    canonical_json_hash,
)
from cpdi_orchestration.models import REQUIRED_RUN_TAGS

_OPTIONAL_RUN_TAGS = frozenset(
    {
        "cpdi/repeat_attempt",
        "cpdi/table_contract_id",
        "cpdi/silver_table_contract_id",
        "cpdi/geography_value",
        "cpdi/geography_scheme",
        "cpdi/geography_code",
        "cpdi/geography_reference_date",
        "cpdi/geography_parent_code",
        "cpdi/model_id",
        "cpdi/model_version",
        "cpdi/source_snapshot_id",
        "cpdi/recommit_silver",
        "cpdi/request_json",
        "cpdi/metric_request_json",
        "cpdi/search_request_json",
        "cpdi/quality_result_json",
        "cpdi/source_snapshots_json",
        "cpdi/source_revision_ids_json",
        "cpdi/partition_values_json",
        "cpdi/activation_evidence_hashes_json",
    }
)
_EVENT_SCALAR_FIELDS = (
    ("source_system_id", "source_system_id"),
    ("asset_id", "asset_id"),
    ("revision_id", "revision_id"),
    ("table_contract_id", "table_contract_id"),
    ("silver_table_contract_id", "silver_table_contract_id"),
)
_EVENT_JSON_FIELDS = (
    ("source_snapshots", "source_snapshots_json"),
    ("source_revision_ids", "source_revision_ids_json"),
    ("partition_values", "partition_values_json"),
    ("activation_evidence_hashes", "activation_evidence_hashes_json"),
)


def safe_run_tags(**values: str | None) -> dict[str, str]:
    tags = {key: "unset" for key in REQUIRED_RUN_TAGS}
    for name, value in values.items():
        key = f"cpdi/{name}"
        if key not in tags and key not in _OPTIONAL_RUN_TAGS:
            raise ValueError(f"RUN_TAG_NOT_APPROVED:{key}")
        if value is not None and not isinstance(value, str):
            raise ValueError(f"RUN_TAG_VALUE_INVALID:{key}")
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


def _configured_pending_context(
    pending_reports: Any, context: dg.SensorEvaluationContext
) -> ReadContext:
    configured = getattr(pending_reports, "read_context", None)
    return configured if isinstance(configured, ReadContext) else _pending_context(context)


def _pending_request(
    pending_reports: Any,
    state: ReportRequestState,
    context: ReadContext,
) -> tuple[ReportRequest, str]:
    getter = getattr(pending_reports, "get_request", None)
    if not callable(getter):
        raise ContractViolation(
            "The pending-report facade cannot return a durable request.",
            code="REPORT_REQUEST_READER_UNAVAILABLE",
        )
    request = getter(str(state.report_id), context)
    if not isinstance(request, ReportRequest):
        try:
            request = ReportRequest.model_validate(request)
        except (TypeError, ValueError) as error:
            raise ContractViolation(
                "The pending report request is invalid.", code="REPORT_REQUEST_INVALID"
            ) from error
    if (
        str(request.report_id) != str(state.report_id)
        or request.tenant_id != state.tenant_id
        or request.requested_by != state.requested_by
        or request.template_code != state.template_code
        or request.template_version != state.template_version
        or canonical_json_hash(request.parameters) != state.parameters_hash.hex_digest
    ):
        raise ContractViolation(
            "The pending report request does not match its durable state.",
            code="REPORT_REQUEST_STATE_MISMATCH",
        )
    request_hash = canonical_json_hash(request.model_dump(mode="json", exclude={"idempotency_key"}))
    return request, request_hash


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
        read_context = _configured_pending_context(resources.pending_reports, context)
        page = resources.pending_reports.list_pending(
            CursorPageRequest(limit=25, cursor=context.cursor), read_context
        )
        if not page.items:
            return dg.SkipReason("NO_PENDING_REPORT_REQUESTS")
        requests: list[dg.RunRequest] = []
        rejected = False
        for state in page.items:
            try:
                request, request_hash = _pending_request(
                    resources.pending_reports, state, read_context
                )
            except (ContractViolation, TypeError, ValueError):
                rejected = True
                continue
            run_key = canonical_json_hash([str(request.report_id), request_hash])
            requests.append(
                dg.RunRequest(
                    run_key=run_key,
                    tags=safe_run_tags(
                        release_id="runtime",
                        package_id="P21",
                        trace_id=f"report-sensor-{run_key[:24]}",
                        request_id=f"report-{request.report_id}",
                        report_id=str(request.report_id),
                        idempotency_key_hash=run_key,
                    ),
                )
            )
        if rejected:
            # Keep the cursor anchored until every item has a durable request;
            # a malformed row must not hide later work or be silently dropped.
            if requests:
                return requests
            return dg.SkipReason("REPORT_REQUEST_DATA_UNAVAILABLE")
        if page.next_cursor is not None:
            context.update_cursor(page.next_cursor)
        return requests or dg.SkipReason("REPORT_REQUEST_DATA_UNAVAILABLE")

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
        rejected = False
        for event in events:
            try:
                projected = _project_event_tags(event)
            except ValueError:
                rejected = True
                continue
            event_hash = canonical_json_hash(event)
            requests.append(
                dg.RunRequest(
                    run_key=event_hash,
                    tags=safe_run_tags(
                        package_id="P21",
                        trace_id=f"sensor-{event_hash[:24]}",
                        request_id=f"sensor-{event_hash[:24]}",
                        idempotency_key_hash=event_hash,
                        **projected,
                    ),
                )
            )
        if next_cursor is not None:
            context.update_cursor(str(next_cursor))
        if requests:
            return requests
        return dg.SkipReason("SENSOR_EVENT_INPUT_INVALID" if rejected else "NO_SENSOR_WORK")

    return projection_sensor


def _project_event_tags(event: Any) -> dict[str, str]:
    """Project only source-backed event fields into approved run tags."""
    if isinstance(event, Mapping):
        values = dict(event)
    else:
        dump = getattr(event, "model_dump", None)
        values = dump(mode="json") if callable(dump) else {}
    nested = values.get("payload")
    if isinstance(nested, Mapping):
        values = {**nested, **values}

    projected: dict[str, str] = {}
    for event_name, tag_name in _EVENT_SCALAR_FIELDS:
        value = values.get(event_name)
        if value is None:
            continue
        if not isinstance(value, str) or not value or value == "unset":
            raise ValueError("SENSOR_EVENT_SCALAR_INVALID")
        projected[tag_name] = value
    required = {"source_system_id", "asset_id", "revision_id"}
    if not required.issubset(projected):
        raise ValueError("SENSOR_EVENT_LINEAGE_REQUIRED")
    for event_name, tag_name in _EVENT_JSON_FIELDS:
        value = values.get(event_name)
        if value is None:
            continue
        if not isinstance(value, (dict, list)):
            raise ValueError("SENSOR_EVENT_JSON_INVALID")
        try:
            encoded = json.dumps(value, sort_keys=True, separators=(",", ":"))
        except (TypeError, ValueError) as error:
            raise ValueError("SENSOR_EVENT_JSON_INVALID") from error
        if len(encoded.encode("utf-8")) > 100_000:
            raise ValueError("SENSOR_EVENT_JSON_TOO_LARGE")
        projected[tag_name] = encoded
    return projected


__all__ = [
    "build_projection_sensor",
    "build_report_sensor",
    "safe_run_tags",
]


def build_repeated_work_sensor(job):
    """P05 issues bounded opaque tickets; Dagster owns delivery and retry runs."""
    import asyncio
    from uuid import uuid4

    from cpdi_contracts.repeated_work import ScheduledPollRequest

    @dg.sensor(
        name="scheduled_watch_sensor",
        job=job,
        minimum_interval_seconds=60,
        default_status=dg.DefaultSensorStatus.STOPPED,
        required_resource_keys={"cpdi"},
    )
    def scheduled_watch_sensor(context: dg.SensorEvaluationContext):
        page = asyncio.run(
            context.resources.cpdi.report_callbacks.repeated_due(
                ScheduledPollRequest(cursor=context.cursor, limit=10), f"watch-sensor-{uuid4()}"
            )
        )
        requests = []
        for ticket in page.items:
            prior = context.instance.get_runs(
                filters=dg.RunsFilter(
                    job_name="scheduled_watch_job", tags={"cpdi/request_id": ticket.dispatch_id}
                ),
                limit=3,
            )
            if any(not run.is_finished for run in prior):
                continue
            if any(run.status is dg.DagsterRunStatus.SUCCESS for run in prior):
                continue
            attempt = (
                max(
                    [
                        ticket.attempt,
                        *(int(run.tags.get("cpdi/repeat_attempt", "1")) for run in prior),
                    ]
                )
                + 1
            )
            if attempt > 3:
                continue
            run_key = canonical_json_hash([ticket.dispatch_id, attempt])
            requests.append(
                dg.RunRequest(
                    run_key=run_key,
                    run_config={
                        "ops": {
                            "execute_scheduled_watch": {
                                "config": {"dispatch_id": ticket.dispatch_id, "attempt": attempt}
                            }
                        }
                    },
                    tags=safe_run_tags(
                        release_id="runtime",
                        package_id="P21",
                        trace_id=f"watch-{run_key[:24]}",
                        request_id=ticket.dispatch_id,
                        idempotency_key_hash=run_key,
                        repeat_attempt=str(attempt),
                    ),
                )
            )
        context.update_cursor(page.next_cursor)
        if requests:
            return requests
        return dg.SkipReason("NO_EXECUTABLE_SCHEDULED_WATCHES")

    return scheduled_watch_sensor
