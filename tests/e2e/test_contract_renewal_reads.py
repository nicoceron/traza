"""Real P07/P09/P03/cache owners over a synthetic HTTP transport, never live data."""

import asyncio
import json
import sqlite3
from contextlib import closing
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from ops.runtime.opportunity_reads import BUCKET, FILL_RESERVATION, OpportunityReads

from cpdi_contracts import ContractViolation, DependencyUnavailable, IntegrityFailure, RateLimited
from cpdi_contracts.renewal_reviews import ContractIdentity, ContractRevalidation
from cpdi_ingest import ManagedHttpClient

FIXTURE = Path(__file__).parents[2] / "fixtures/opportunities/contract-renewal-review.json"
NOW = datetime(2026, 10, 2, 12, tzinfo=UTC).timestamp()


@pytest.fixture
def environment(tmp_path, monkeypatch):
    from ops.runtime import opportunity_reads

    raw = json.loads(FIXTURE.read_text())
    calls = []
    current = [NOW]
    mode = ["valid"]
    clients = []

    async def resolver(host):
        assert host == "www.datos.gov.co"
        return ["8.8.8.8"]

    async def transport(request):
        calls.append(request)
        assert request.method == "GET" and request.url.host == "www.datos.gov.co"
        assert "authorization" not in request.headers and "cookie" not in request.headers
        if mode[0] == "cancel":
            raise asyncio.CancelledError
        metadata = request.url.path.startswith("/api/views/")
        if mode[0] == "forbidden":
            return httpx.Response(403, json={"message": "isolated refusal"})
        payload = deepcopy(raw["metadata"] if metadata else [raw["raw_row"]])
        if mode[0] == "duplicate" and not metadata:
            payload.append(deepcopy(payload[0]))
        if mode[0] == "schema" and metadata:
            payload["columns"][0]["dataTypeName"] = "number"
        if metadata:
            payload["owner"] = {"contact": "SYNTHETIC-METADATA-CONTACT-MUST-NOT-RETAIN"}
        return httpx.Response(200, json=payload)

    def factory(registry, work, **kwargs):
        # Transport alone is substituted; normal host/status/body policy, spool,
        # SHA receipts, normalization and object readback run unchanged.
        client = httpx.AsyncClient(transport=httpx.MockTransport(transport))
        clients.append(client)

        class FixtureHttp(ManagedHttpClient):
            async def close(self):
                await super().close()
                await client.aclose()

        return FixtureHttp(registry, work, client=client, resolver=resolver, **kwargs)

    monkeypatch.setattr(opportunity_reads, "ManagedHttpClient", factory)
    service = OpportunityReads(
        tmp_path / "state", scratch_root=tmp_path / "scratch", now=lambda: current[0]
    )
    return service, raw, calls, current, mode, clients


def attempts(service):
    with closing(sqlite3.connect(service.cache.path)) as db:
        return db.execute("SELECT status,reserved FROM attempts ORDER BY started,id").fetchall()


def test_explicit_reads_never_relabel_cache_and_resolve_survives_restart(environment):
    service, raw, calls, current, _, clients = environment
    identity = ContractIdentity.model_validate(raw["proof"]["identity"])
    first = ContractRevalidation.model_validate(asyncio.run(service.revalidate_contract(identity)))
    assert len(calls) == 3
    assert list(calls[1].url.params.multi_items()) == [tuple(pair) for pair in raw["query"]]
    assert all(not request.url.query for request in (calls[0], calls[2]))
    assert list(service.scratch.iterdir()) == [] and all(client.is_closed for client in clients)
    assert service.resolve_contract(first.proof_id) == first.model_dump(mode="json")
    assert len(calls) == 3  # Save/readback is source-free.
    with pytest.raises(RateLimited):
        asyncio.run(service.revalidate_contract(identity))
    assert len(calls) == 3  # Normal per-key cooldown still applies.
    current[0] += 61  # Still well inside discovery's six-hour cache lifetime.
    second = asyncio.run(service.revalidate_contract(identity))
    assert len(calls) == 6
    assert second["identity"] == first.identity.model_dump(mode="json")
    assert len(attempts(service)) == 2
    assert all(
        status == "succeeded" and 0 < count < FILL_RESERVATION
        for status, count in attempts(service)
    )
    restarted = OpportunityReads(service.root, scratch_root=service.scratch.parent)
    assert restarted.resolve_contract(first.proof_id) == first.model_dump(mode="json")
    for path in (service.root / "objects").rglob("*"):
        if path.is_file():
            assert b"SYNTHETIC-METADATA-CONTACT" not in path.read_bytes()


@pytest.mark.parametrize(
    "mode,expected",
    [
        ("forbidden", DependencyUnavailable),
        ("duplicate", ContractViolation),
        ("schema", ContractViolation),
        ("cancel", asyncio.CancelledError),
    ],
)
def test_failed_or_cancelled_fresh_read_never_falls_back_to_prior_proof(
    environment, mode, expected
):
    service, raw, calls, current, behavior, clients = environment
    identity = ContractIdentity.model_validate(raw["proof"]["identity"])
    original = asyncio.run(service.revalidate_contract(identity))
    current[0] += 61
    behavior[0] = mode
    with pytest.raises(expected):
        asyncio.run(service.revalidate_contract(identity))
    assert len(calls) > 3
    assert attempts(service)[-1][0] != "succeeded"
    assert attempts(service)[-1][1] == FILL_RESERVATION
    assert list(service.scratch.iterdir()) == [] and all(client.is_closed for client in clients)
    assert service.resolve_contract(original["proof_id"]) == original


def test_source_projection_corruption_fails_retained_replay(environment):
    service, raw, _, _, _, _ = environment
    proof = asyncio.run(
        service.revalidate_contract(ContractIdentity.model_validate(raw["proof"]["identity"]))
    )
    projection = (
        service.root
        / "objects"
        / BUCKET
        / "projections"
        / (proof["responses"][1]["body_sha256"] + ".json")
    )
    projection.write_bytes(b"[]")
    with pytest.raises(IntegrityFailure):
        service.resolve_contract(proof["proof_id"])


def test_budget_refusal_precedes_http_and_scratch_is_scoped(environment, monkeypatch):
    from ops.runtime import opportunity_reads

    service, raw, calls, _, _, _ = environment
    unrelated = service.scratch / "not-a-run"
    unrelated.mkdir()
    orphan = service.scratch / "run-interrupted"
    orphan.mkdir()
    (orphan / "partial").write_bytes(b"isolated scratch")
    monkeypatch.setattr(opportunity_reads, "MIN_FREE_BYTES", service.free_bytes())
    with pytest.raises(DependencyUnavailable):
        asyncio.run(
            service.revalidate_contract(ContractIdentity.model_validate(raw["proof"]["identity"]))
        )
    assert calls == [] and attempts(service) == []
    assert not orphan.exists() and unrelated.is_dir()
