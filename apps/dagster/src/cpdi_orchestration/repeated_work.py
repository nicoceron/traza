"""Deliver bounded scheduled-watch tickets through the signed P20 callback.

P20's RepeatedWorkService owns actual batch/watch execution and P05 finalization.
Dagster never claims source rows or writes application state directly.
"""

SCHEDULED_RETRY_DELAY_SECONDS = 30
SCHEDULED_MAX_RUNTIME_SECONDS = 1800


def build_repeated_work_job(resources):
    """One opaque scheduled ticket per Dagster run, delegated through P20."""
    import asyncio

    import dagster as dg
    from cpdi_contracts import DependencyUnavailable
    from cpdi_contracts.repeated_work import ScheduledExecuteRequest
    from cpdi_orchestration.sensors import safe_run_tags

    @dg.op(
        name="execute_scheduled_watch",
        required_resource_keys={"cpdi"},
        config_schema={"dispatch_id": str, "attempt": int},
    )
    def execute_scheduled_watch(context):
        request = ScheduledExecuteRequest.model_validate(context.op_config)
        try:
            result = asyncio.run(
                context.resources.cpdi.report_callbacks.repeated_execute(request, context.run_id)
            )
        except DependencyUnavailable as error:
            if error.to_error_detail().code != "CALLBACK_DELIVERY_FAILED":
                raise
            # Retry uncertain delivery with the same dispatch/attempt/run binding.
            # A blanket RetryPolicy also retries Dagster's cancellation exception.
            raise dg.RetryRequested(
                max_retries=2, seconds_to_wait=SCHEDULED_RETRY_DELAY_SECONDS
            ) from error
        if result.state in {"pending", "running"}:
            raise dg.RetryRequested(max_retries=2, seconds_to_wait=SCHEDULED_RETRY_DELAY_SECONDS)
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
        # DefaultRunLauncher cannot health-check a worker after its code server
        # disappears. The monitoring daemon's job deadline still ends that run.
        # See SCHEDULED_WORK_PROCESS_RECOVERY.md for the retry/lease budget.
        tags={
            **safe_run_tags(
                release_id="runtime", package_id="P21", trace_id="dagster", request_id="dagster"
            ),
            "dagster/max_runtime": str(SCHEDULED_MAX_RUNTIME_SECONDS),
        },
    )
    def scheduled_watch_job():
        execute_scheduled_watch()

    return scheduled_watch_job
