"""Bounded repeated-work execution through a P20 gateway, never direct P05 writes.

The gateway uses the existing signed callback transport. All source work occurs
between claim and completion calls. Each claim carries its stable operation key
so a worker restart reuses an already committed source refresh.
"""

from __future__ import annotations

from typing import Protocol

from cpdi_contracts.repeated_work import ClaimedItem, ClaimedWatch, RefreshResult


class RepeatedWorkGateway(Protocol):
    async def claim_item(self, batch_id: str) -> ClaimedItem | None: ...
    async def complete_item(
        self, claim: ClaimedItem, result: RefreshResult | None, error_code: str | None
    ) -> None: ...
    async def claim_watch(self, watch_id: str) -> ClaimedWatch | None: ...
    async def complete_watch(
        self, claim: ClaimedWatch, result: RefreshResult | None, error_code: str | None
    ) -> None: ...


class WorkflowRefreshProducer(Protocol):
    async def refresh(
        self, case_id: str, policy_version: str, operation_key: str, expected_revision: int
    ) -> RefreshResult: ...


class RepeatedWorkExecution:
    """One Dagster run processes at most ten queued items or one due watch.

    Do not catch cancellation: a interrupted process leaves its lease, which the
    durable queue reclaims after expiry. Provider errors produce bounded codes;
    exception text may contain confidential query or connection information.
    """

    def __init__(self, gateway: RepeatedWorkGateway, producer: WorkflowRefreshProducer):
        self.gateway = gateway
        self.producer = producer

    async def batch(self, batch_id: str, *, maximum_items: int = 10) -> int:
        if not 1 <= maximum_items <= 10:
            raise ValueError("Repeated work runs process between one and ten items")
        completed = 0
        for _ in range(maximum_items):
            claim = await self.gateway.claim_item(batch_id)
            if claim is None:
                break
            try:
                result = await self.producer.refresh(
                    claim.case_id, claim.policy_version, claim.operation_key, claim.case_revision
                )
            except Exception:
                await self.gateway.complete_item(claim, None, "SOURCE_REFRESH_FAILED")
            else:
                await self.gateway.complete_item(claim, result, None)
            completed += 1
        return completed

    async def watch(self, watch_id: str) -> bool:
        claim = await self.gateway.claim_watch(watch_id)
        if claim is None:
            return False
        try:
            result = await self.producer.refresh(
                claim.case_id, claim.policy_version, claim.operation_key, claim.case_revision
            )
        except Exception:
            await self.gateway.complete_watch(claim, None, "SOURCE_REFRESH_FAILED")
        else:
            await self.gateway.complete_watch(claim, result, None)
        return True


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
