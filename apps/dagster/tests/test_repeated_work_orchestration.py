"""Queue orchestration bounds and cancellation preserve restartable leases."""

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from cpdi_contracts.repeated_work import ClaimedItem
from cpdi_orchestration.repeated_work import RepeatedWorkExecution


class Gateway:
    def __init__(self):
        self.claims = 0
        self.completed = []

    async def claim_item(self, batch_id):
        self.claims += 1
        return ClaimedItem(
            batch_id=batch_id,
            row_id=str(self.claims),
            case_id="isolated-case",
            case_revision=3,
            policy_version="p1",
            lease_token=uuid4().hex,
            lease_until=datetime(2026, 9, 22, tzinfo=UTC),
            operation_key=f"op:{self.claims}",
        )

    async def complete_item(self, claim, result, error_code):
        self.completed.append((claim, result, error_code))


class Producer:
    def __init__(self, error):
        self.error = error
        self.calls = []

    async def refresh(self, case_id, policy_version, operation_key, expected_revision):
        self.calls.append((case_id, policy_version, operation_key, expected_revision))
        raise self.error


def test_bounded_failure_reports_exclude_provider_error_text():
    gateway = Gateway()
    producer = Producer(RuntimeError("private source text"))
    count = asyncio.run(RepeatedWorkExecution(gateway, producer).batch("test-batch"))
    assert count == 10 and gateway.claims == 10
    assert {entry[2] for entry in gateway.completed} == {"SOURCE_REFRESH_FAILED"}
    assert producer.calls[0] == ("isolated-case", "p1", "op:1", 3)
    with pytest.raises(ValueError):
        asyncio.run(RepeatedWorkExecution(gateway, producer).batch("test-batch", maximum_items=11))


def test_cancelled_worker_leaves_claim_for_expiry_recovery():
    gateway = Gateway()
    producer = Producer(asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(RepeatedWorkExecution(gateway, producer).batch("test-batch"))
    assert gateway.claims == 1 and gateway.completed == []
