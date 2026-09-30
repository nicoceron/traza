"""Hourly bounded purge of expired private drafts through the signed P20 callback."""

import asyncio
from datetime import UTC, datetime

import dagster as dg
from cpdi_contracts import canonical_json_hash
from cpdi_contracts.workspace import DraftPurgeRequest
from cpdi_orchestration.sensors import safe_run_tags

MAX_BATCHES = 10


def build_draft_expiry_definitions(resources):
    @dg.op(name="purge_expired_drafts", required_resource_keys={"cpdi"})
    def purge_expired_drafts(context):
        callbacks, purged, remaining = context.resources.cpdi.report_callbacks, 0, True
        for batch in range(MAX_BATCHES):
            result = asyncio.run(
                callbacks.draft_purge(DraftPurgeRequest(limit=100), f"{context.run_id}-{batch}")
            )
            purged, remaining = purged + result.purged, result.remaining
            if not remaining:
                break
        # Remaining work is reported, never hidden; the next hourly run continues it.
        context.add_output_metadata({"purged": purged, "remaining": remaining})
        return {"purged": purged, "remaining": remaining}

    @dg.job(
        name="draft_expiry_job",
        executor_def=dg.in_process_executor,
        resource_defs={"cpdi": dg.ResourceDefinition.hardcoded_resource(resources)},
    )
    def draft_expiry_job():
        purge_expired_drafts()

    @dg.sensor(
        name="draft_expiry_sensor",
        job=draft_expiry_job,
        minimum_interval_seconds=3600,
        default_status=dg.DefaultSensorStatus.STOPPED,
    )
    def draft_expiry_sensor(context: dg.SensorEvaluationContext):
        hour = datetime.now(UTC).strftime("%Y%m%d%H")
        return dg.RunRequest(
            run_key=f"draft-expiry-{hour}",
            tags=safe_run_tags(
                release_id="runtime",
                package_id="P21",
                trace_id=f"draft-expiry-{hour}",
                request_id=f"draft-expiry-{hour}",
                idempotency_key_hash=canonical_json_hash(["draft-expiry", hour]),
            ),
        )

    return draft_expiry_job, draft_expiry_sensor
