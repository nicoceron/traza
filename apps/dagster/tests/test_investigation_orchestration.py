"""Real definitions: opaque investigation tickets, bounded launches, signed callbacks."""

import asyncio
import json
from dataclasses import replace

import httpx
import pytest

import dagster as dg
from cpdi_api import CallbackSigner
from cpdi_contracts import DependencyUnavailable
from cpdi_contracts.investigations import (
    InvestigationTicket,
    InvestigationTicketPage,
    InvestigationTicketReceipt,
)
from cpdi_orchestration.callbacks import SignedReportStateCallbackClient
from cpdi_orchestration.definitions import build_definitions

TICKET = InvestigationTicket(run_id="run_00000001", step_id="directory", attempt=1)


def test_sensor_launches_each_ticket_at_most_three_times_and_never_concurrently(services):
    class Callbacks:
        async def investigation_due(self, payload, run_id):
            assert payload.limit == 10 and run_id.startswith("investigation-poll-")
            return InvestigationTicketPage(items=[TICKET], next_cursor="")

    resources = replace(services["resources"], report_callbacks=Callbacks())
    definitions = build_definitions(resources)
    sensor = definitions.resolve_sensor_def("investigation_step_sensor")
    assert sensor.default_status == dg.DefaultSensorStatus.STOPPED
    with dg.DagsterInstance.ephemeral() as instance:
        context = dg.build_sensor_context(
            instance=instance, resources={"cpdi": resources}, definitions=definitions
        )
        request = sensor.evaluate_tick(context).run_requests[0]
        assert request.run_config["ops"]["execute_investigation_step"]["config"] == {
            "run_id": "run_00000001",
            "step_id": "directory",
            "attempt": 1,
        }
        launched = 0
        while request is not None:
            run = instance.create_run_for_job(
                definitions.resolve_job_def("investigation_step_job"),
                run_config=request.run_config,
                tags=request.tags,
            )
            launched += 1
            assert sensor.evaluate_tick(context).run_requests == []  # in flight
            instance.report_run_failed(run)
            requests = sensor.evaluate_tick(context).run_requests
            request = requests[0] if requests else None
        assert launched == 3


def test_job_records_actual_step_outcome_without_inventing_success(services):
    calls = []

    class Callbacks:
        async def investigation_execute(self, payload, run_id):
            calls.append((payload, run_id))
            return InvestigationTicketReceipt(
                run_id=payload.run_id, step_id=payload.step_id, state="failed", run_state="failed"
            )

    resources = replace(services["resources"], report_callbacks=Callbacks())
    job = build_definitions(resources).resolve_job_def("investigation_step_job")
    result = job.execute_in_process(
        run_config={
            "ops": {"execute_investigation_step": {"config": TICKET.model_dump(mode="json")}}
        }
    )
    assert result.success and len(calls) == 1
    assert result.output_for_node("execute_investigation_step")["state"] == "failed"


def test_callback_signs_canonical_ticket_and_rejects_foreign_receipt(callback_secret):
    def handler(request):
        CallbackSigner.from_file(callback_secret).verify(
            request.headers["X-CPDI-Internal-Signature"],
            "investigation-run",
            "POST",
            request.url.path,
            request.content,
        )
        assert request.url.path == "/internal/v1/investigations:execute"
        assert json.loads(request.content) == TICKET.model_dump(mode="json")
        return httpx.Response(
            200,
            json={
                "run_id": "run_other",
                "step_id": "directory",
                "state": "succeeded",
                "run_state": "succeeded",
            },
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            callback = SignedReportStateCallbackClient(
                "http://api:8001", callback_secret, client=http
            )
            return await callback.investigation_execute(TICKET, "investigation-run")

    with pytest.raises(DependencyUnavailable) as failure:
        asyncio.run(run())
    assert failure.value.to_error_detail().code == "CALLBACK_RESULT_INVALID"
