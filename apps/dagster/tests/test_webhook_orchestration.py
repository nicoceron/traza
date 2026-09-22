"""Real definitions and bounded opaque scheduling, without external receivers."""

from dataclasses import replace

import dagster as dg
from cpdi_contracts.webhooks import HookReceipt, HookTicket, HookTicketPage
from cpdi_orchestration.definitions import build_definitions


def test_webhook_sensor_uses_actual_run_status_and_keeps_logical_attempt(services):
    class Callbacks:
        async def webhook_due(self, payload, run_id):
            assert payload.limit == 10 and run_id.startswith("webhook-poll-")
            return HookTicketPage(items=[HookTicket(delivery_id="delivery_12345678", attempt=1)])

    resources = replace(services["resources"], report_callbacks=Callbacks())
    definitions = build_definitions(resources)
    dg.Definitions.validate_loadable(definitions)
    sensor = definitions.resolve_sensor_def("webhook_delivery_sensor")
    assert sensor.default_status == dg.DefaultSensorStatus.STOPPED
    with dg.DagsterInstance.ephemeral() as instance:
        context = dg.build_sensor_context(
            instance=instance, resources={"cpdi": resources}, definitions=definitions
        )
        first = sensor.evaluate_tick(context).run_requests[0]
        prior = first
        for _ in range(3):
            run = instance.create_run_for_job(
                definitions.resolve_job_def("webhook_delivery_job"),
                run_config=prior.run_config,
                tags=prior.tags,
            )
            assert sensor.evaluate_tick(context).run_requests == []
            instance.report_run_failed(run)
            requests = sensor.evaluate_tick(context).run_requests
            if requests:
                prior = requests[0]
                assert prior.run_key != first.run_key
                assert prior.run_config["ops"]["deliver_webhook"]["config"]["attempt"] == 1
        assert requests == []


def test_webhook_job_returns_real_receipt_without_claiming_receiver_success(services):
    calls = []

    class Callbacks:
        async def webhook_execute(self, payload, run_id):
            calls.append((payload, run_id))
            return HookReceipt(delivery_id=payload.delivery_id, state="pending")

    resources = replace(services["resources"], report_callbacks=Callbacks())
    job = build_definitions(resources).resolve_job_def("webhook_delivery_job")
    result = job.execute_in_process(
        run_config={
            "ops": {
                "deliver_webhook": {"config": {"delivery_id": "delivery_12345678", "attempt": 1}}
            }
        }
    )
    assert result.success and len(calls) == 1
    assert result.output_for_node("deliver_webhook")["state"] == "pending"


def test_webhook_callback_signs_canonical_ticket_and_rejects_wrong_receipt(callback_secret):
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
            "hook-run",
            "POST",
            request.url.path,
            request.content,
        )
        assert json.loads(request.content) == {"delivery_id": "delivery_12345678", "attempt": 1}
        return httpx.Response(200, json={"delivery_id": "delivery_wrong000", "state": "delivered"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            callback = SignedReportStateCallbackClient(
                "http://api:8001", callback_secret, client=http
            )
            return await callback.webhook_execute(
                HookTicket(delivery_id="delivery_12345678", attempt=1), "hook-run"
            )

    with pytest.raises(DependencyUnavailable) as failure:
        asyncio.run(run())
    assert failure.value.to_error_detail().code == "CALLBACK_RESULT_INVALID"
