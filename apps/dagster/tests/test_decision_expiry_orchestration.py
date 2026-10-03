"""Real definitions for bounded approval expiry through signed callbacks only."""

import asyncio
import json
from dataclasses import replace

import httpx
import pytest

import dagster as dg
from cpdi_api import CallbackSigner
from cpdi_contracts.decision_expiry import DecisionExpiryRequest, DecisionExpiryResult
from cpdi_orchestration.callbacks import SignedReportStateCallbackClient
from cpdi_orchestration.definitions import build_definitions


def result(**values):
    return DecisionExpiryResult(
        **{
            "expired": 0,
            "superseded": 0,
            "blocked": 0,
            "blocked_codes": [],
            "next_cursor": None,
            "index_pending": False,
            **values,
        }
    )


def test_expiry_job_follows_the_cursor_within_ten_batches_and_reports_the_rest(services):
    calls = []

    class Callbacks:
        async def decision_expiry(self, payload, run_id):
            calls.append((payload.limit, payload.cursor, run_id))
            return result(
                expired=99,
                blocked=1,
                blocked_codes=["WORK_OWNER_INVALID"],
                next_cursor=f"cursor-{len(calls)}",
            )

    resources = replace(services["resources"], report_callbacks=Callbacks())
    job = build_definitions(resources).resolve_job_def("decision_expiry_job")
    outcome = job.execute_in_process()
    assert outcome.success
    assert len(calls) == 10 and {limit for limit, _, _ in calls} == {100}
    assert [cursor for _, cursor, _ in calls] == [None] + [f"cursor-{n}" for n in range(1, 10)]
    assert len({run_id for _, _, run_id in calls}) == 10
    assert outcome.output_for_node("expire_lapsed_decisions") == {
        "expired": 990,
        "superseded": 0,
        "blocked": 10,
        "blocked_codes": ["WORK_OWNER_INVALID"],
        "remaining": True,
        "index_pending": False,
    }


def test_expiry_job_stops_on_the_last_page_and_sensor_is_stopped_by_default(services):
    class Callbacks:
        async def decision_expiry(self, payload, run_id):
            return result(expired=2, superseded=1, index_pending=True)

    definitions = build_definitions(replace(services["resources"], report_callbacks=Callbacks()))
    outcome = definitions.resolve_job_def("decision_expiry_job").execute_in_process()
    assert outcome.output_for_node("expire_lapsed_decisions") == {
        "expired": 2,
        "superseded": 1,
        "blocked": 0,
        "blocked_codes": [],
        "remaining": False,
        "index_pending": True,
    }
    sensor = definitions.resolve_sensor_def("decision_expiry_sensor")
    assert sensor.default_status == dg.DefaultSensorStatus.STOPPED
    assert sensor.minimum_interval_seconds == 3600
    with dg.DagsterInstance.ephemeral() as instance:
        context = dg.build_sensor_context(instance=instance, definitions=definitions)
        request = sensor.evaluate_tick(context).run_requests[0]
        assert request.run_key.startswith("decision-expiry-")


def test_failed_callback_fails_the_run_instead_of_claiming_expiry(services):
    class Callbacks:
        async def decision_expiry(self, payload, run_id):
            raise RuntimeError("callback unavailable")

    resources = replace(services["resources"], report_callbacks=Callbacks())
    job = build_definitions(resources).resolve_job_def("decision_expiry_job")
    with pytest.raises(RuntimeError):
        job.execute_in_process()


def test_client_signs_the_exact_body_and_validates_the_result(callback_secret):
    observed = []

    def handler(request):
        CallbackSigner.from_file(callback_secret).verify(
            request.headers["X-CPDI-Internal-Signature"],
            request.headers["X-CPDI-Run-Id"],
            request.method,
            request.url.path,
            request.content,
        )
        observed.append((request.url.path, json.loads(request.content)))
        if len(observed) == 1:
            return httpx.Response(200, json=result(expired=1).model_dump(mode="json"))
        return httpx.Response(200, json={**result().model_dump(mode="json"), "blocked": 1})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = SignedReportStateCallbackClient(
                "http://api:8001", callback_secret, client=http
            )
            first = await client.decision_expiry(DecisionExpiryRequest(), "expiry-run")
            with pytest.raises(ValueError):
                await client.decision_expiry(DecisionExpiryRequest(cursor="next"), "expiry-run")
            return first

    assert asyncio.run(run()).expired == 1
    assert observed == [
        ("/internal/v1/decisions:expire", {"cursor": None, "limit": 100}),
        ("/internal/v1/decisions:expire", {"cursor": "next", "limit": 100}),
    ]
