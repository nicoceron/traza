"""The executor respects the user's confirmed item bound before any source work."""

import asyncio
from types import SimpleNamespace

import pytest

from cpdi_api.repeated_work_execution import RepeatedWorkService
from cpdi_contracts import Conflict


def executor(monkeypatch):
    service = RepeatedWorkService(None, None)
    actions = []
    retained = SimpleNamespace(version=4)

    def transaction(_context, method, *args):
        actions.append(method)
        if method == "begin_batch_execution" and args[1].expected_version != retained.version:
            raise Conflict("Batch changed.", code="REPEAT_VERSION_CONFLICT")
        return object() if method == "claim_execution_item" else None

    async def refresh(_claim, _context):
        actions.append("source_refresh")
        return [], None

    monkeypatch.setattr(service, "_execution_replay", lambda *_args: None)
    monkeypatch.setattr(service, "_transaction", transaction)
    monkeypatch.setattr(service, "_read", lambda *_args: retained)
    monkeypatch.setattr(service, "refresh", refresh)
    return service, actions, retained


def test_confirmed_bound_limits_claims_and_source_calls(monkeypatch):
    service, actions, retained = executor(monkeypatch)
    result = asyncio.run(
        service.execute_batch("isolated", object(), max_items=2, expected_version=4)
    )
    assert result is retained
    assert (
        actions
        == ["begin_batch_execution"]
        + ["claim_execution_item", "source_refresh", "complete_refresh"] * 2
    )


def test_stale_batch_confirmation_stops_before_claim_or_source(monkeypatch):
    service, actions, _retained = executor(monkeypatch)
    with pytest.raises(Conflict) as failure:
        asyncio.run(service.execute_batch("isolated", object(), max_items=2, expected_version=3))
    assert failure.value.to_error_detail().code == "REPEAT_VERSION_CONFLICT"
    assert actions == ["begin_batch_execution"]
