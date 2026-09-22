"""Dagster schedules opaque delivery tickets; only signed P20 commands can send."""

import asyncio
from uuid import uuid4

import dagster as dg
from cpdi_contracts import canonical_json_hash
from cpdi_contracts.webhooks import HookPoll, HookTicket
from cpdi_orchestration.sensors import safe_run_tags


class WebhookCallbacks:
    def __init__(self, signed_callbacks):
        self.callbacks = signed_callbacks

    async def due(self, payload, run_id):
        return await self.callbacks.webhook_due(payload, run_id)

    async def execute(self, payload, run_id):
        return await self.callbacks.webhook_execute(payload, run_id)


def build_webhook_definitions(resources):
    @dg.op(
        name="deliver_webhook",
        required_resource_keys={"cpdi"},
        config_schema={"delivery_id": str, "attempt": int},
        retry_policy=dg.RetryPolicy(max_retries=2, delay=5),
    )
    def deliver_webhook(context):
        ticket = HookTicket.model_validate(context.op_config)
        receipt = asyncio.run(
            WebhookCallbacks(context.resources.cpdi.report_callbacks).execute(
                ticket, context.run_id
            )
        )
        if receipt.state == "sending":
            raise dg.RetryRequested(max_retries=2, seconds_to_wait=5)
        context.add_output_metadata(
            {"delivery_id": receipt.delivery_id, "delivery_state": receipt.state}
        )
        return receipt.model_dump(mode="json")

    @dg.job(
        name="webhook_delivery_job",
        executor_def=dg.in_process_executor,
        resource_defs={"cpdi": dg.ResourceDefinition.hardcoded_resource(resources)},
    )
    def webhook_delivery_job():
        deliver_webhook()

    @dg.sensor(
        name="webhook_delivery_sensor",
        job=webhook_delivery_job,
        minimum_interval_seconds=60,
        default_status=dg.DefaultSensorStatus.STOPPED,
        required_resource_keys={"cpdi"},
    )
    def webhook_delivery_sensor(context: dg.SensorEvaluationContext):
        page = asyncio.run(
            WebhookCallbacks(context.resources.cpdi.report_callbacks).due(
                HookPoll(cursor=context.cursor or "", limit=10), f"webhook-poll-{uuid4()}"
            )
        )
        requests = []
        for ticket in page.items:
            logical = canonical_json_hash(ticket.model_dump(mode="json"))
            prior = context.instance.get_runs(
                filters=dg.RunsFilter(
                    job_name="webhook_delivery_job",
                    tags={
                        "cpdi/request_id": ticket.delivery_id,
                        "cpdi/idempotency_key_hash": logical,
                    },
                ),
                limit=3,
            )
            if any(not item.is_finished for item in prior) or len(prior) >= 3:
                continue
            run_key = canonical_json_hash([logical, len(prior) + 1])
            requests.append(
                dg.RunRequest(
                    run_key=run_key,
                    run_config={
                        "ops": {"deliver_webhook": {"config": ticket.model_dump(mode="json")}}
                    },
                    tags=safe_run_tags(
                        release_id="runtime",
                        package_id="P21",
                        trace_id=f"webhook-{run_key[:20]}",
                        request_id=ticket.delivery_id,
                        idempotency_key_hash=logical,
                    ),
                )
            )
        context.update_cursor(page.next_cursor)
        return requests or dg.SkipReason("NO_EXECUTABLE_WEBHOOK_DELIVERIES")

    return webhook_delivery_job, webhook_delivery_sensor
