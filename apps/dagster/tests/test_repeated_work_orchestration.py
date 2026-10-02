"""Actual scheduled definitions preserve ticket delivery and real run-status retry."""


def test_scheduled_sensor_uses_ticket_and_real_run_status(services):
    from dataclasses import replace

    import dagster as dg
    from cpdi_contracts.repeated_work import ScheduledDispatch, ScheduledDispatchPage
    from cpdi_orchestration.definitions import build_definitions

    class Callbacks:
        async def repeated_due(self, payload, run_id):
            assert payload.limit == 10 and run_id.startswith("watch-sensor-")
            return ScheduledDispatchPage(
                items=[ScheduledDispatch(dispatch_id="dispatch_12345678", attempt=0)]
            )

    resources = replace(services["resources"], report_callbacks=Callbacks())
    definitions = build_definitions(resources)
    sensor = definitions.resolve_sensor_def("scheduled_watch_sensor")
    with dg.DagsterInstance.ephemeral() as instance:
        context = dg.build_sensor_context(
            instance=instance, resources={"cpdi": resources}, definitions=definitions
        )
        first = sensor.evaluate_tick(context).run_requests[0]
        assert first.run_config["ops"]["execute_scheduled_watch"]["config"] == {
            "dispatch_id": "dispatch_12345678",
            "attempt": 1,
        }
        run = instance.create_run_for_job(
            definitions.resolve_job_def("scheduled_watch_job"),
            run_config=first.run_config,
            tags=first.tags,
        )
        assert sensor.evaluate_tick(context).run_requests == []
        instance.report_run_failed(run)
        retry = sensor.evaluate_tick(context).run_requests[0]
        assert retry.run_key != first.run_key
        assert retry.run_config["ops"]["execute_scheduled_watch"]["config"]["attempt"] == 2


def test_scheduled_job_delegates_ticket_to_callback(services):
    from dataclasses import replace

    from cpdi_contracts.repeated_work import ScheduledDispatchResult
    from cpdi_orchestration.definitions import build_definitions

    calls = []

    class Callbacks:
        async def repeated_execute(self, payload, run_id):
            calls.append((payload, run_id))
            return ScheduledDispatchResult(dispatch_id=payload.dispatch_id, state="completed")

    resources = replace(services["resources"], report_callbacks=Callbacks())
    definitions = build_definitions(resources)
    result = definitions.resolve_job_def("scheduled_watch_job").execute_in_process(
        run_config={
            "ops": {
                "execute_scheduled_watch": {
                    "config": {"dispatch_id": "dispatch_12345678", "attempt": 1}
                }
            }
        }
    )
    assert result.success
    assert len(calls) == 1 and calls[0][0].dispatch_id == "dispatch_12345678"
    assert result.output_for_node("execute_scheduled_watch")["state"] == "completed"
