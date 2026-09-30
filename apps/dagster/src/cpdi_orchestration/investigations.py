"""P21 schedules opaque investigation step tickets; only signed P20 calls execute them.

The sensor asks P05 (through the private listener) for the next step of each
active run, including a step whose lease expired after a worker or API restart.
Each Dagster run executes exactly one ticket. P05 leases make a duplicated or
late ticket harmless: it cannot claim a completed or live-leased step again.
"""

import asyncio
from uuid import uuid4

import dagster as dg
from cpdi_contracts import canonical_json_hash
from cpdi_contracts.investigations import InvestigationPoll, InvestigationTicket
from cpdi_orchestration.sensors import safe_run_tags


def build_investigation_definitions(resources):
    @dg.op(
        name="execute_investigation_step",
        required_resource_keys={"cpdi"},
        config_schema={"run_id": str, "step_id": str, "attempt": int},
        retry_policy=dg.RetryPolicy(max_retries=2, delay=30),
    )
    def execute_investigation_step(context):
        ticket = InvestigationTicket.model_validate(context.op_config)
        receipt = asyncio.run(
            context.resources.cpdi.report_callbacks.investigation_execute(ticket, context.run_id)
        )
        # A failed source read is a retained product outcome, not an orchestration failure.
        context.add_output_metadata(
            {
                "investigation_run": receipt.run_id,
                "step_id": receipt.step_id,
                "step_state": receipt.state,
                "run_state": receipt.run_state,
            }
        )
        return receipt.model_dump(mode="json")

    @dg.job(
        name="investigation_step_job",
        executor_def=dg.in_process_executor,
        resource_defs={"cpdi": dg.ResourceDefinition.hardcoded_resource(resources)},
        tags=safe_run_tags(
            release_id="runtime", package_id="P21", trace_id="dagster", request_id="dagster"
        ),
    )
    def investigation_step_job():
        execute_investigation_step()

    @dg.sensor(
        name="investigation_step_sensor",
        job=investigation_step_job,
        minimum_interval_seconds=30,
        default_status=dg.DefaultSensorStatus.STOPPED,
        required_resource_keys={"cpdi"},
    )
    def investigation_step_sensor(context: dg.SensorEvaluationContext):
        page = asyncio.run(
            context.resources.cpdi.report_callbacks.investigation_due(
                InvestigationPoll(cursor=context.cursor or "", limit=10),
                f"investigation-poll-{uuid4()}",
            )
        )
        requests = []
        for ticket in page.items:
            logical = canonical_json_hash(ticket.model_dump(mode="json"))
            prior = context.instance.get_runs(
                filters=dg.RunsFilter(
                    job_name="investigation_step_job",
                    tags={"cpdi/request_id": ticket.run_id, "cpdi/idempotency_key_hash": logical},
                ),
                limit=3,
            )
            # One in-flight Dagster run per ticket and at most three launches of it.
            if any(not item.is_finished for item in prior) or len(prior) >= 3:
                continue
            run_key = canonical_json_hash([logical, len(prior) + 1])
            requests.append(
                dg.RunRequest(
                    run_key=run_key,
                    run_config={
                        "ops": {
                            "execute_investigation_step": {"config": ticket.model_dump(mode="json")}
                        }
                    },
                    tags=safe_run_tags(
                        release_id="runtime",
                        package_id="P21",
                        trace_id=f"investigation-{run_key[:20]}",
                        request_id=ticket.run_id,
                        idempotency_key_hash=logical,
                    ),
                )
            )
        context.update_cursor(page.next_cursor)
        return requests or dg.SkipReason("NO_EXECUTABLE_INVESTIGATION_STEPS")

    return investigation_step_job, investigation_step_sensor
