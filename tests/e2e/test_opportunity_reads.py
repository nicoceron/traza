"""Real P03/P05/locks with synthetic stored fixtures, never mocked runtime IO.

Synthetic receipt-shaped fixtures below exercise retention validation, not HTTP
success. The opt-in live test is the only source of actual acquisition receipts.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from ops.runtime.opportunity_reads import (
    BUCKET,
    FILL_RESERVATION,
    FILL_SECONDS,
    MAX_BYTES,
    STORAGE_BUDGET,
    TTL,
    OpportunityReads,
    host_policy,
    safe_cause,
)

from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    HashRef,
    IntegrityFailure,
    NotFound,
    RateLimited,
    ResourceLimitExceeded,
    canonical_json_dumps,
)
from cpdi_contracts.opportunities import SOURCES, BuyerResult, BuyerScope, BuyerSnapshot
from cpdi_source_socrata import (
    BUYER_DISCOVERY_HOST as HOST,
    buyer_used_schema as used_schema,
    normalize_buyer_snapshot as normalize_snapshot,
)

NOW = datetime(2026, 9, 11, 12, tzinfo=UTC).timestamp()


def reader(tmp_path, now=lambda: NOW):
    return OpportunityReads(tmp_path / "state", scratch_root=tmp_path / "scratch", now=now)


def seed(service, request=None):
    """Persist a declared synthetic acquisition fixture through real P03/P05."""
    request = request or BuyerScope(stage="plans", term="aseo", year=2025, limit=2)
    meta = {
        "id": SOURCES[request.stage],
        "rowsUpdatedAt": 1789100000,
        "owner": {"displayName": "synthetic-metadata-owner-MUST-NOT-RETAIN"},
        "columns": [
            {"fieldName": name, "dataTypeName": kind} for name, kind in used_schema(request).items()
        ],
    }
    stamp = datetime.fromtimestamp(service.now(), UTC).isoformat()
    snapshot = normalize_snapshot(request, [], meta, meta, observed_at=stamp)
    key, run_id = service.cache_key(request), "synthetic-retention-fixture"
    service._reserve(key, run_id)
    responses = []
    for index in range(3):
        body = b"[]" if index == 1 else canonical_json_dumps(meta).encode()
        endpoint = "resource" if index == 1 else "api/views"
        responses.append(
            {
                "url": f"{HOST}/{endpoint}/{SOURCES[request.stage]}.json",
                "status": 200,
                "retrieved_at": stamp,
                "body_sha256": hashlib.sha256(body).hexdigest(),
                "size_bytes": len(body),
            }
        )
    with tempfile.TemporaryDirectory(prefix="run-", dir=service.scratch) as directory:
        work = Path(directory)
        projection = work / "selected-rows.json"
        projection.write_bytes(b"[]")
        ref, retained = service._retain(
            snapshot,
            work,
            projection_path=projection,
            metadata_before=meta,
            metadata_after=meta,
            responses=responses,
        )
    service.cache.commit(key, run_id, service.now(), ref)
    service.cache.account(run_id, retained + sum(item["size_bytes"] for item in responses))
    return request, snapshot, ref


def test_real_store_cache_restart_and_network_free_resolve_without_index(tmp_path):
    service = reader(tmp_path)
    request, snapshot, _ = seed(service)
    result = asyncio.run(service.read(request))
    assert BuyerResult.model_validate(result).cache_state == "reused"
    assert result["snapshot"] == snapshot.model_dump(mode="json")
    assert list(service.scratch.iterdir()) == []
    # The disposable cache can disappear: immutable resolution has no dependence on it.
    service.cache.path.unlink()
    restarted = reader(tmp_path)
    assert restarted.cache.lookup(restarted.cache_key(request)) is None
    assert restarted.resolve(snapshot.snapshot_id) == result["snapshot"]
    assert len(list((service.root / "objects" / BUCKET).rglob("*.json"))) == 3
    for path in (service.root / "objects").rglob("*.json"):
        assert b"synthetic-metadata-owner-MUST-NOT-RETAIN" not in path.read_bytes()


def test_ttl_expiration_does_not_prevent_resolution_or_return_stale(tmp_path):
    current = [NOW]
    service = reader(tmp_path, lambda: current[0])
    request, snapshot, _ = seed(service)
    current[0] += TTL
    assert service._cached(request) is None
    assert service.resolve(snapshot.snapshot_id) == snapshot.model_dump(mode="json")
    # A real persisted acquisition ceiling blocks the fresh fill BEFORE networking.
    service.cache.reserve(
        "exhausted", "budget", current[0], STORAGE_BUDGET - FILL_RESERVATION, STORAGE_BUDGET
    )
    with pytest.raises(DependencyUnavailable) as failure:
        asyncio.run(service.read(request))
    assert failure.value.to_error_detail().code == "BUYER_EVIDENCE_BUDGET"
    assert service.resolve(snapshot.snapshot_id)["snapshot_id"] == snapshot.snapshot_id


@pytest.mark.parametrize("kind", ["snapshot", "projection", "bundle"])
def test_every_immutable_object_is_hash_verified_on_resolve_and_cache_read(tmp_path, kind):
    service = reader(tmp_path)
    request, snapshot, _ = seed(service)
    directory = {"snapshot": "snapshots", "projection": "projections", "bundle": "provenance"}[kind]
    target = next((service.root / "objects" / BUCKET / directory).rglob("*.json"))
    target.write_bytes(target.read_bytes() + b" ")
    for action in (
        lambda: service.resolve(snapshot.snapshot_id),
        lambda: asyncio.run(service.read(request)),
    ):
        with pytest.raises(IntegrityFailure):
            action()
    assert list(service.scratch.iterdir()) == []


def test_cache_reference_hash_and_scope_binding_fail_closed(tmp_path):
    service = reader(tmp_path)
    request, snapshot, ref = seed(service)
    key = service.cache_key(request)
    invalid = ref.model_copy(update={"sha256": HashRef(hex_digest="0" * 64)})
    service.cache.commit(key, "synthetic-retention-fixture", NOW, invalid)
    with pytest.raises(IntegrityFailure):
        asyncio.run(service.read(request))
    foreign = BuyerScope(stage="contracts", term="aseo", year=2025)
    service.cache.commit(service.cache_key(foreign), "synthetic-retention-fixture", NOW, ref)
    with pytest.raises(IntegrityFailure):
        asyncio.run(service.read(foreign))
    assert service.resolve(snapshot.snapshot_id)["dataset_id"] == "9sue-ezhx"


def test_bundle_is_required_and_replays_original_projection(tmp_path):
    service = reader(tmp_path)
    _, snapshot, _ = seed(service)
    bundle_path = next((service.root / "objects" / BUCKET / "provenance").rglob("*.json"))
    bundle = json.loads(bundle_path.read_bytes())
    assert bundle["metadata_bodies_retained"] is False
    assert bundle["original_projection_sha256"] == hashlib.sha256(b"[]").hexdigest()
    assert len(bundle["responses"]) == 3
    assert bundle["metadata_before"]["rowsUpdatedAt"] == bundle["metadata_after"]["rowsUpdatedAt"]
    bundle_path.unlink()
    with pytest.raises(IntegrityFailure):
        service.resolve(snapshot.snapshot_id)


def test_rehashed_bundle_cannot_change_original_projection_binding(tmp_path):
    service = reader(tmp_path)
    _, snapshot, _ = seed(service)
    bundle_path = next((service.root / "objects" / BUCKET / "provenance").rglob("*.json"))
    bundle = json.loads(bundle_path.read_bytes())
    bundle["original_projection_sha256"] = "0" * 64
    changed = canonical_json_dumps(bundle).encode()
    # Even a new filename matching the changed manifest cannot bypass replay/hash binding.
    changed_path = bundle_path.with_name(hashlib.sha256(changed).hexdigest() + ".json")
    changed_path.write_bytes(changed)
    bundle_path.unlink()
    with pytest.raises(IntegrityFailure):
        service.resolve(snapshot.snapshot_id)


def test_daily_and_acquisition_caps_are_actual_p05_checks(tmp_path):
    service = reader(tmp_path)
    for index in range(100):
        service.cache.reserve(f"key-{index}", f"run-{index}", NOW - 100, 1, STORAGE_BUDGET)
    with pytest.raises(RateLimited) as failure:
        asyncio.run(service.read(BuyerScope(stage="plans", term="aseo", year=2025)))
    assert failure.value.to_error_detail().code == "BUYER_QUERY_BUDGET"
    assert list(service.scratch.iterdir()) == []


def test_actual_storage_ceiling_without_allocating_half_gigabyte(tmp_path):
    service = reader(tmp_path)
    # Sparse test-owned file; accounting must use logical bytes and reject before HTTP.
    with (service.root / "existing-evidence").open("wb") as stream:
        stream.truncate(STORAGE_BUDGET)
    with pytest.raises(DependencyUnavailable) as failure:
        service._reserve("key", "run")
    assert failure.value.to_error_detail().code == "BUYER_EVIDENCE_BUDGET"


def test_concurrent_misses_recheck_real_completed_cache_under_kernel_lock(tmp_path):
    service = reader(tmp_path)
    request = BuyerScope(stage="plans", term="aseo", year=2025, limit=2)

    async def run():
        async with service._fill_lock():
            tasks = [asyncio.create_task(service.read(request)) for _ in range(4)]
            await asyncio.sleep(0.1)
            assert not any(task.done() for task in tasks)
            seed(service, request)
        return await asyncio.gather(*tasks)

    results = asyncio.run(run())
    assert all(result["cache_state"] == "reused" for result in results)
    assert len({result["snapshot"]["snapshot_id"] for result in results}) == 1
    assert list(service.scratch.iterdir()) == []


def test_waiting_cancellation_releases_resources_and_orphan_cleanup_is_scoped(tmp_path):
    service = reader(tmp_path)
    request = BuyerScope(stage="plans", term="aseo", year=2025)
    orphan = service.scratch / "run-interrupted"
    orphan.mkdir()
    (orphan / "partial").write_bytes(b"synthetic interrupted scratch")
    unrelated = service.scratch / "unrelated"
    unrelated.mkdir()

    async def run():
        async with service._fill_lock():
            pending = asyncio.create_task(service.read(request))
            await asyncio.sleep(0.05)
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
            assert orphan.exists()  # A waiter cannot sweep another process's scratch.
            service._cleanup()
        async with service._fill_lock():
            pass

    asyncio.run(run())
    assert not orphan.exists() and unrelated.exists()


def test_policy_and_resolve_validation_are_closed(tmp_path):
    policy = host_policy()
    assert policy.allowed_hosts == {"www.datos.gov.co"}
    assert policy.allowed_methods == {"GET"} and not policy.allowed_redirect_hosts
    assert policy.max_response_bytes == MAX_BYTES and policy.max_attempts == 2
    assert FILL_SECONDS <= 45
    service = reader(tmp_path)
    for invalid in ("../../elsewhere", "https://www.datos.gov.co/a", "bd-" + "a" * 63):
        with pytest.raises(ContractViolation):
            service.resolve(invalid)
    with pytest.raises(NotFound):
        service.resolve("bd-" + "a" * 64)


def test_safe_failure_details_preserve_codes_not_exception_text_or_source_values():
    error = DependencyUnavailable(
        "private response, credentials or URL must never escape",
        code="FETCH_RETRIES_EXHAUSTED",
        details={"status_code": 503, "transport_category": "read_error", "url": "private"},
    )
    assert safe_cause(error, "contracts") == {
        "stage": "contracts",
        "cause_code": "FETCH_RETRIES_EXHAUSTED",
        "status_code": 503,
        "transport_category": "read_error",
    }
    assert safe_cause(ValueError("sensitive raw body"), "plans") == {
        "stage": "plans",
        "cause_code": "BUYER_LOCAL_VALUE_ERROR",
    }


def test_real_lock_contention_returns_busy_inside_total_deadline(tmp_path):
    service = reader(tmp_path)
    request = BuyerScope(stage="plans", term="aseo", year=2025)

    async def run():
        async with service._fill_lock():
            started = time.monotonic()
            with pytest.raises(RateLimited) as failure:
                await service.read(request)
            assert failure.value.to_error_detail().code == "BUYER_FILL_BUSY"
            assert time.monotonic() - started < FILL_SECONDS

    asyncio.run(run())
    assert service.cache.lookup(service.cache_key(request)) is None
    assert list(service.scratch.iterdir()) == []


def test_oversized_or_unapproved_projection_is_not_retained(tmp_path):
    service = reader(tmp_path)
    _, snapshot, _ = seed(service)
    before = set((service.root / "objects").rglob("*.json"))
    bundle_path = next((service.root / "objects" / BUCKET / "provenance").rglob("*.json"))
    bundle = json.loads(bundle_path.read_bytes())
    with tempfile.TemporaryDirectory(prefix="run-", dir=service.scratch) as directory:
        work = Path(directory)
        projection = work / "projection.json"
        for body, expected in (
            (b" " * (MAX_BYTES + 1), ResourceLimitExceeded),
            (b'[{"supplier_secret":"must-not-retain"}]', ContractViolation),
            (b'[{"description":"one","description":"two"}]', ValueError),
        ):
            projection.write_bytes(body)
            with pytest.raises(expected):
                service._retain(
                    snapshot,
                    work,
                    projection_path=projection,
                    metadata_before=bundle["metadata_before"],
                    metadata_after=bundle["metadata_after"],
                    responses=bundle["responses"],
                )
    assert set((service.root / "objects").rglob("*.json")) == before
    assert list(service.scratch.iterdir()) == []


@pytest.mark.live
@pytest.mark.parametrize("stage", ["plans", "processes", "contracts"])
def test_bounded_real_stage_read_cache_restart_and_provenance(tmp_path, stage):
    """One fill per stage; no raw values leave the isolated temporary store."""
    service = OpportunityReads(tmp_path / "state", scratch_root=tmp_path / "scratch")
    request = BuyerScope(
        stage=stage,
        term="aseo",
        year=2025,
        department=None if stage == "plans" else "05",
        limit=2,
    )
    first = BuyerResult.model_validate(asyncio.run(service.read(request)))
    assert first.cache_state == "fetched"
    restarted = OpportunityReads(tmp_path / "state", scratch_root=tmp_path / "scratch")
    second = BuyerResult.model_validate(asyncio.run(restarted.read(request)))
    assert second.cache_state == "reused" and first.snapshot == second.snapshot
    assert (
        BuyerSnapshot.model_validate(restarted.resolve(first.snapshot.snapshot_id))
        == first.snapshot
    )
    assert first.snapshot.returned_count <= 2
    assert list(service.scratch.iterdir()) == []
    bundle_path = next((service.root / "objects" / BUCKET / "provenance").rglob("*.json"))
    bundle = json.loads(bundle_path.read_bytes())
    assert len(bundle["responses"]) == 3
    assert all(
        item["status"] == 200 and item["size_bytes"] <= MAX_BYTES for item in bundle["responses"]
    )
    print(
        json.dumps(
            {
                "stage": stage,
                "snapshot_id": first.snapshot.snapshot_id,
                "rows": first.snapshot.returned_count,
                "truncated": first.snapshot.truncated,
                "response_bytes": [item["size_bytes"] for item in bundle["responses"]],
                "source_revision": first.snapshot.source_revision,
                "bundle_verified": True,
                "cache_reused": True,
                "scratch_empty": True,
            }
        )
    )
