"""Single Dagster Definitions composition root owned by P21."""

from __future__ import annotations

import dagster as dg
from cpdi_orchestration.assets import ASSET_RECORDS, build_assets
from cpdi_orchestration.decisions import build_decision_expiry_definitions
from cpdi_orchestration.descriptors import validate_descriptors
from cpdi_orchestration.documents import build_document_definitions
from cpdi_orchestration.drafts import build_draft_expiry_definitions
from cpdi_orchestration.models import OrchestrationResources
from cpdi_orchestration.repeated_work import build_repeated_work_job
from cpdi_orchestration.runtime import lazy_resources
from cpdi_orchestration.sensors import (
    build_projection_sensor,
    build_repeated_work_sensor,
    build_report_sensor,
    safe_run_tags,
)
from cpdi_orchestration.webhooks import build_webhook_definitions

JOB_SELECTIONS = {
    "scan_source_job": ("catalog/source_scan", "catalog/source_assets"),
    "refresh_asset_job": (
        "raw/source_revisions",
        "lake/bronze_tables",
        "lake/silver_tables",
        "quality/results",
    ),
    "parse_revision_job": (
        "lake/bronze_tables",
        "lake/silver_tables",
        "quality/results",
    ),
    "quality_revision_job": ("quality/results",),
    "materialize_metrics_job": (
        "geography/resolutions",
        "metrics/materializations",
    ),
    "rebuild_search_job": ("search/document_chunks", "search/lance_index"),
    "render_report_job": ("reports/artifacts",),
    "full_release_validation_job": ("release/evidence",),
}

SCHEDULE_RECORDS = (
    ("daily_source_scan_schedule", "0 5 * * *", "scan_source_job"),
    ("priority_asset_refresh_schedule", "0 */6 * * *", "refresh_asset_job"),
    ("nightly_quality_schedule", "0 1 * * *", "quality_revision_job"),
    ("daily_search_refresh_schedule", "0 4 * * *", "rebuild_search_job"),
    ("weekly_maintenance_schedule", "0 2 * * 0", "full_release_validation_job"),
)


def _build_jobs() -> dict[str, dg.UnresolvedAssetJobDefinition]:
    common_tags = safe_run_tags(
        release_id="runtime",
        package_id="P21",
        trace_id="dagster",
        request_id="dagster",
    )
    return {
        name: dg.define_asset_job(
            name=name,
            selection=[dg.AssetKey(item.split("/")) for item in selection],
            run_tags=common_tags,
            executor_def=dg.in_process_executor,
            op_retry_policy=dg.RetryPolicy(
                max_retries=3,
                delay=1,
                backoff=dg.Backoff.EXPONENTIAL,
            ),
        )
        for name, selection in JOB_SELECTIONS.items()
    }


def _build_schedules(
    jobs: dict[str, dg.UnresolvedAssetJobDefinition],
) -> tuple[dg.ScheduleDefinition, ...]:
    return tuple(
        dg.ScheduleDefinition(
            name=name,
            cron_schedule=cron,
            job=jobs[job_name],
            execution_timezone="America/Bogota",
            default_status=dg.DefaultScheduleStatus.STOPPED,
        )
        for name, cron, job_name in SCHEDULE_RECORDS
    )


def build_definitions(resources: OrchestrationResources) -> dg.Definitions:
    """Build the one deterministic, loadable R1 definition set."""

    validate_descriptors()
    assets = build_assets()
    if tuple(record.key for record in ASSET_RECORDS) != tuple(
        "/".join(next(iter(item.keys)).path) for item in assets
    ):
        raise ValueError("ASSET_FACTORY_ORDER_DRIFT")
    jobs = _build_jobs()
    schedules = _build_schedules(jobs)
    repeated_work_job = build_repeated_work_job(resources)
    webhook_job, webhook_sensor = build_webhook_definitions(resources)
    from cpdi_orchestration.investigations import build_investigation_definitions

    investigation_job, investigation_sensor = build_investigation_definitions(resources)
    draft_job, draft_sensor = build_draft_expiry_definitions(resources)
    decision_job, decision_sensor = build_decision_expiry_definitions(resources)
    document_job, document_sensor = build_document_definitions(resources)
    sensors = (
        build_repeated_work_sensor(repeated_work_job),
        webhook_sensor,
        draft_sensor,
        decision_sensor,
        document_sensor,
        build_report_sensor(jobs["render_report_job"]),
        build_projection_sensor("stale_asset_sensor", "catalog_state", jobs["refresh_asset_job"]),
        build_projection_sensor(
            "reconciliation_sensor", "ingestion.reconciler", jobs["refresh_asset_job"]
        ),
        investigation_sensor,
    )
    definitions = dg.Definitions(
        assets=assets,
        jobs=[
            *jobs.values(),
            repeated_work_job,
            webhook_job,
            investigation_job,
            draft_job,
            decision_job,
            document_job,
        ],
        schedules=schedules,
        sensors=sensors,
        resources={"cpdi": resources},
        metadata={"cpdi/contract_version": "1.0"},
    )
    dg.Definitions.validate_loadable(definitions)
    return definitions


# Import remains loadable without credentials or writable state. Execution
# resolves the explicit runtime factory through the lazy resource proxies.
defs = build_definitions(lazy_resources())


def validate_definitions_loadable() -> None:
    """Validate the public composition root inside the P21 framework boundary."""

    dg.Definitions.validate_loadable(defs)


__all__ = [
    "JOB_SELECTIONS",
    "SCHEDULE_RECORDS",
    "build_definitions",
    "defs",
    "validate_definitions_loadable",
]
