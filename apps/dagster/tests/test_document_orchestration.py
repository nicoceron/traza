"""Document work is scheduled as opaque signed tickets; Dagster never touches bytes."""

from dataclasses import replace

import dagster as dg
from cpdi_contracts.documents import DocumentWorkReceipt, DocumentWorkTicket, DocumentWorkTicketPage
from cpdi_orchestration.definitions import build_definitions


def test_document_sensor_is_stopped_and_bounds_logical_attempts(services):
    class Callbacks:
        async def document_due(self, payload, run_id):
            assert payload.limit == 10 and run_id.startswith("document-poll-")
            return DocumentWorkTicketPage(
                items=[DocumentWorkTicket(subject_id="document_00000001", step="scan", attempt=1)],
                next_cursor="",
            )

    resources = replace(services["resources"], report_callbacks=Callbacks())
    definitions = build_definitions(resources)
    dg.Definitions.validate_loadable(definitions)
    sensor = definitions.resolve_sensor_def("document_processing_sensor")
    assert sensor.default_status == dg.DefaultSensorStatus.STOPPED
    with dg.DagsterInstance.ephemeral() as instance:
        context = dg.build_sensor_context(
            instance=instance, resources={"cpdi": resources}, definitions=definitions
        )
        first = sensor.evaluate_tick(context).run_requests[0]
        assert first.run_config["ops"]["process_document_step"]["config"] == {
            "subject_id": "document_00000001",
            "step": "scan",
            "attempt": 1,
        }
        prior = first
        for _ in range(3):
            run = instance.create_run_for_job(
                definitions.resolve_job_def("document_processing_job"),
                run_config=prior.run_config,
                tags=prior.tags,
            )
            assert sensor.evaluate_tick(context).run_requests == []
            instance.report_run_failed(run)
            requests = sensor.evaluate_tick(context).run_requests
            if requests:
                prior = requests[0]
        assert requests == []


def test_document_job_reports_the_p05_receipt(services):
    calls = []

    class Callbacks:
        async def document_execute(self, payload, run_id):
            calls.append((payload, run_id))
            return DocumentWorkReceipt(
                subject_id=payload.subject_id, step=payload.step, state="scan_unavailable"
            )

    resources = replace(services["resources"], report_callbacks=Callbacks())
    job = build_definitions(resources).resolve_job_def("document_processing_job")
    result = job.execute_in_process(
        run_config={
            "ops": {
                "process_document_step": {
                    "config": {"subject_id": "document_00000001", "step": "scan", "attempt": 1}
                }
            }
        }
    )
    assert result.success and len(calls) == 1
    assert result.output_for_node("process_document_step")["state"] == "scan_unavailable"


def test_document_callback_signs_ticket_and_rejects_foreign_receipt(callback_secret):
    import asyncio
    import json

    import httpx
    import pytest

    from cpdi_api import CallbackSigner
    from cpdi_contracts import DependencyUnavailable
    from cpdi_orchestration.callbacks import SignedReportStateCallbackClient

    def handler(request):
        CallbackSigner.from_file(callback_secret).verify(
            request.headers["X-CPDI-Internal-Signature"],
            "document-run",
            "POST",
            request.url.path,
            request.content,
        )
        assert request.url.path == "/internal/v1/documents:execute"
        assert json.loads(request.content) == {
            "attempt": 1,
            "step": "extract",
            "subject_id": "document_00000001",
        }
        return httpx.Response(
            200, json={"subject_id": "document_other", "step": "extract", "state": "completed"}
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            callback = SignedReportStateCallbackClient(
                "http://api:8001", callback_secret, client=http
            )
            return await callback.document_execute(
                DocumentWorkTicket(subject_id="document_00000001", step="extract", attempt=1),
                "document-run",
            )

    with pytest.raises(DependencyUnavailable) as failure:
        asyncio.run(run())
    assert failure.value.to_error_detail().code == "CALLBACK_RESULT_INVALID"
