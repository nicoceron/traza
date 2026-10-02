"""Deliver bounded scheduled-watch tickets through the signed P20 callback.

P20's RepeatedWorkService owns actual batch/watch execution and P05 finalization.
Dagster never claims source rows or writes application state directly.
"""


def build_repeated_work_job(resources):
    """One opaque scheduled ticket per Dagster run, delegated through P20."""
    import asyncio

    import dagster as dg
    from cpdi_contracts.repeated_work import ScheduledExecuteRequest
    from cpdi_orchestration.sensors import safe_run_tags

    @dg.op(
        name="execute_scheduled_watch",
        required_resource_keys={"cpdi"},
        config_schema={"dispatch_id": str, "attempt": int},
        retry_policy=dg.RetryPolicy(max_retries=2, delay=30),
    )
    def execute_scheduled_watch(context):
        request = ScheduledExecuteRequest.model_validate(context.op_config)
        result = asyncio.run(
            context.resources.cpdi.report_callbacks.repeated_execute(request, context.run_id)
        )
        if result.state in {"pending", "running"}:
            raise dg.RetryRequested(max_retries=2, seconds_to_wait=30)
        if result.state == "failed":
            raise dg.Failure("SCHEDULED_EXECUTION_FAILED", allow_retries=False)
        context.add_output_metadata(
            {
                "dispatch_id": result.dispatch_id,
                "dispatch_state": result.state,
                "source_error": result.error_code or "none",
            }
        )
        return result.model_dump(mode="json")

    @dg.job(
        name="scheduled_watch_job",
        resource_defs={"cpdi": dg.ResourceDefinition.hardcoded_resource(resources)},
        executor_def=dg.in_process_executor,
        tags=safe_run_tags(
            release_id="runtime", package_id="P21", trace_id="dagster", request_id="dagster"
        ),
    )
    def scheduled_watch_job():
        execute_scheduled_watch()

    return scheduled_watch_job
