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
