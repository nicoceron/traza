"""Real definitions for bounded expired-draft deletion through signed callbacks only."""

from dataclasses import replace

import pytest

import dagster as dg
from cpdi_contracts.workspace import DraftPurgeResult
from cpdi_orchestration.definitions import build_definitions


def test_expiry_job_is_bounded_and_reports_remaining_work(services):
    calls = []

    class Callbacks:
        async def draft_purge(self, payload, run_id):
            calls.append((payload.limit, run_id))
            return DraftPurgeResult(purged=100, remaining=True)

    resources = replace(services["resources"], report_callbacks=Callbacks())
    definitions = build_definitions(resources)
    result = definitions.resolve_job_def("draft_expiry_job").execute_in_process()
    assert result.success
    # Ten bounded batches per run; the rest is reported for the next hourly run.
    assert len(calls) == 10 and {limit for limit, _ in calls} == {100}
    assert len({run_id for _, run_id in calls}) == 10
    assert result.output_for_node("purge_expired_drafts") == {"purged": 1000, "remaining": True}


def test_expiry_job_stops_when_nothing_remains_and_sensor_is_stopped_by_default(services):
    class Callbacks:
        async def draft_purge(self, payload, run_id):
            return DraftPurgeResult(purged=3, remaining=False)

    resources = replace(services["resources"], report_callbacks=Callbacks())
    definitions = build_definitions(resources)
    result = definitions.resolve_job_def("draft_expiry_job").execute_in_process()
    assert result.output_for_node("purge_expired_drafts") == {"purged": 3, "remaining": False}
    sensor = definitions.resolve_sensor_def("draft_expiry_sensor")
    assert sensor.default_status == dg.DefaultSensorStatus.STOPPED
    assert sensor.minimum_interval_seconds == 3600
    with dg.DagsterInstance.ephemeral() as instance:
        context = dg.build_sensor_context(instance=instance, definitions=definitions)
        request = sensor.evaluate_tick(context).run_requests[0]
        assert request.run_key.startswith("draft-expiry-")


def test_failed_callback_fails_the_run_instead_of_claiming_deletion(services):
    class Callbacks:
        async def draft_purge(self, payload, run_id):
            raise RuntimeError("callback unavailable")

    resources = replace(services["resources"], report_callbacks=Callbacks())
    job = build_definitions(resources).resolve_job_def("draft_expiry_job")
    with pytest.raises(RuntimeError):
        job.execute_in_process()
