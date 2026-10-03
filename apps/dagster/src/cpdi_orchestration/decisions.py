"""Hourly bounded expiry of lapsed approvals through the signed P20 callback."""

import asyncio
from datetime import UTC, datetime

import dagster as dg
from cpdi_contracts import canonical_json_hash
from cpdi_contracts.decision_expiry import DecisionExpiryRequest
from cpdi_orchestration.sensors import safe_run_tags

MAX_BATCHES = 10


def build_decision_expiry_definitions(resources):
    @dg.op(name="expire_lapsed_decisions", required_resource_keys={"cpdi"})
    def expire_lapsed_decisions(context):
        callbacks = context.resources.cpdi.report_callbacks
        totals = {"expired": 0, "superseded": 0, "blocked": 0}
        codes, cursor, index_pending = set(), None, False
        for batch in range(MAX_BATCHES):
            result = asyncio.run(
                callbacks.decision_expiry(
                    DecisionExpiryRequest(limit=100, cursor=cursor), f"{context.run_id}-{batch}"
                )
            )
            for outcome in totals:
                totals[outcome] += getattr(result, outcome)
            codes.update(result.blocked_codes)
            cursor, index_pending = result.next_cursor, index_pending or result.index_pending
            if cursor is None:
                break
        # Remaining, refused and unindexed work is reported, never hidden; the next
        # hourly run starts again and retries refused cases against their current head.
        summary = {
            **totals,
            "blocked_codes": sorted(codes),
            "remaining": cursor is not None,
            "index_pending": index_pending,
        }
        context.add_output_metadata(summary)
        return summary

    @dg.job(
        name="decision_expiry_job",
        executor_def=dg.in_process_executor,
        resource_defs={"cpdi": dg.ResourceDefinition.hardcoded_resource(resources)},
    )
    def decision_expiry_job():
        expire_lapsed_decisions()

    @dg.sensor(
        name="decision_expiry_sensor",
        job=decision_expiry_job,
        minimum_interval_seconds=3600,
        default_status=dg.DefaultSensorStatus.STOPPED,
    )
    def decision_expiry_sensor(context: dg.SensorEvaluationContext):
        hour = datetime.now(UTC).strftime("%Y%m%d%H")
        return dg.RunRequest(
            run_key=f"decision-expiry-{hour}",
            tags=safe_run_tags(
                release_id="runtime",
                package_id="P21",
                trace_id=f"decision-expiry-{hour}",
                request_id=f"decision-expiry-{hour}",
                idempotency_key_hash=canonical_json_hash(["decision-expiry", hour]),
            ),
        )

    return decision_expiry_job, decision_expiry_sensor
