"""Dagster schedules leased document steps; only signed P20 commands touch documents.

Scanning, text extraction, purges and abandoned-upload reconciliation all run in the
private P20 listener, which owns the object store and scanner configuration. Dagster
only discovers opaque tickets, keeps run history and retries a bounded number of
times; P05 leases make interrupted runs recoverable after lease expiry.
"""

import asyncio
from uuid import uuid4

import dagster as dg
from cpdi_contracts import canonical_json_hash
from cpdi_contracts.documents import DocumentWorkPoll, DocumentWorkTicket
from cpdi_orchestration.sensors import safe_run_tags


def build_document_definitions(resources):
    @dg.op(
        name="process_document_step",
        required_resource_keys={"cpdi"},
        config_schema={"subject_id": str, "step": str, "attempt": int},
        retry_policy=dg.RetryPolicy(max_retries=1, delay=10),
    )
    def process_document_step(context):
        ticket = DocumentWorkTicket.model_validate(context.op_config)
        receipt = asyncio.run(
            context.resources.cpdi.report_callbacks.document_execute(ticket, context.run_id)
        )
        context.add_output_metadata(
            {"subject_id": receipt.subject_id, "step": receipt.step, "state": receipt.state}
        )
        return receipt.model_dump(mode="json")

    @dg.job(
        name="document_processing_job",
        executor_def=dg.in_process_executor,
        resource_defs={"cpdi": dg.ResourceDefinition.hardcoded_resource(resources)},
    )
    def document_processing_job():
        process_document_step()

    @dg.sensor(
        name="document_processing_sensor",
        job=document_processing_job,
        minimum_interval_seconds=30,
        default_status=dg.DefaultSensorStatus.STOPPED,
        required_resource_keys={"cpdi"},
    )
    def document_processing_sensor(context: dg.SensorEvaluationContext):
        page = asyncio.run(
            context.resources.cpdi.report_callbacks.document_due(
                DocumentWorkPoll(cursor=context.cursor or "", limit=10),
                f"document-poll-{uuid4()}",
            )
        )
        requests = []
        for ticket in page.items:
            logical = canonical_json_hash(ticket.model_dump(mode="json"))
            prior = context.instance.get_runs(
                filters=dg.RunsFilter(
                    job_name="document_processing_job",
                    tags={
                        "cpdi/request_id": ticket.subject_id,
                        "cpdi/idempotency_key_hash": logical,
                    },
                ),
                limit=3,
            )
            # P05 attempts are authoritative; Dagster never runs a ticket concurrently.
            if any(not item.is_finished for item in prior) or len(prior) >= 3:
                continue
            run_key = canonical_json_hash([logical, len(prior) + 1])
            requests.append(
                dg.RunRequest(
                    run_key=run_key,
                    run_config={
                        "ops": {"process_document_step": {"config": ticket.model_dump(mode="json")}}
                    },
                    tags=safe_run_tags(
                        release_id="runtime",
                        package_id="P21",
                        trace_id=f"document-{run_key[:20]}",
                        request_id=ticket.subject_id,
                        idempotency_key_hash=logical,
                    ),
                )
            )
        context.update_cursor(page.next_cursor)
        return requests or dg.SkipReason("NO_DUE_DOCUMENT_WORK")

    return document_processing_job, document_processing_sensor
