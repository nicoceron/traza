"""Demand-aware materialization policy proofs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from cpdi_contracts import (
    FetchRequest,
    HashRef,
    PlannedFetch,
    SnapshotPlan,
    SourceRevisionSummary,
)
from cpdi_orchestration.materialization import (
    MaterializationController,
    MaterializationPolicy,
)

NOW = datetime(2026, 8, 29, 12, tzinfo=UTC)


def _policy(
    strategy: str = "cache_on_demand", *, freshness: int = 3600, stale: int = 86400
) -> MaterializationPolicy:
    return MaterializationPolicy.from_record(
        {
            "portfolio_id": "fixture-source",
            "source_system_id": "fixture",
            "execution_policy": {
                "strategy": strategy,
                "freshness_ttl_seconds": freshness,
                "stale_if_error_seconds": stale,
                "promotion_review_after_requests": 3 if strategy == "cache_on_demand" else None,
                "scratch_retention_seconds": 0,
                "retain_raw_evidence": True,
            },
        }
    )


def _plan(*, mode: str = "full_snapshot", role: str = "data") -> SnapshotPlan:
    return SnapshotPlan(
        asset_id="asset-1",
        mode=mode,
        parts=[
            PlannedFetch(
                part_id="part-1",
                role=role,
                request=FetchRequest(
                    source_system_id="fixture",
                    asset_id="asset-1",
                    url="https://example.com/data.json",
                    host_policy_id="fixture-policy",
                    idempotency_key="fixture-request-1",
                ),
            )
        ],
        access_class="PUBLIC",
    )


def _revision(age_seconds: int) -> SourceRevisionSummary:
    return SourceRevisionSummary(
        revision_id="revision-1",
        asset_id="asset-1",
        body_hash=HashRef(hex_digest="a" * 64),
        retrieved_at=NOW - timedelta(seconds=age_seconds),
        source_updated_at=None,
        status="raw",
    )


def test_policy_requires_disposable_scratch_and_immutable_raw_evidence() -> None:
    record = {
        "portfolio_id": "invalid",
        "source_system_id": "fixture",
        "execution_policy": {
            "strategy": "scheduled_materialization",
            "freshness_ttl_seconds": 60,
            "stale_if_error_seconds": 120,
            "promotion_review_after_requests": None,
            "scratch_retention_seconds": 1,
            "retain_raw_evidence": True,
        },
    }
    with pytest.raises(ValueError, match="scratch data must be disposable"):
        MaterializationPolicy.from_record(record)
    record["execution_policy"]["scratch_retention_seconds"] = 0
    record["execution_policy"]["retain_raw_evidence"] = False
    with pytest.raises(ValueError, match="retain fetched raw evidence"):
        MaterializationPolicy.from_record(record)


def test_fresh_revision_is_reused_without_a_source_fetch() -> None:
    decision = MaterializationController().decide(
        policy=_policy(),
        plan=_plan(),
        previous=_revision(3599),
        request={"execution_intent": "analysis"},
        now=NOW,
    )
    assert decision.action == "reuse"
    assert decision.reason_code == "FRESH_REVISION_REUSED"


def test_on_demand_data_defers_schedule_but_fetches_for_analysis() -> None:
    controller = MaterializationController()
    scheduled = controller.decide(
        policy=_policy(),
        plan=_plan(),
        previous=None,
        request=None,
        now=NOW,
    )
    requested = controller.decide(
        policy=_policy(),
        plan=_plan(),
        previous=None,
        request={"execution_intent": "analysis"},
        now=NOW,
    )
    assert (scheduled.action, scheduled.reason_code) == (
        "defer",
        "ON_DEMAND_DATA_NOT_REQUESTED",
    )
    assert (requested.action, requested.reason_code) == ("fetch", "REVISION_MISSING")


def test_catalog_only_blocks_data_but_can_refresh_metadata() -> None:
    controller = MaterializationController()
    data = controller.decide(
        policy=_policy("catalog_only"),
        plan=_plan(),
        previous=None,
        request={"execution_intent": "analysis"},
        now=NOW,
    )
    metadata = controller.decide(
        policy=_policy("catalog_only"),
        plan=_plan(mode="metadata_only", role="metadata"),
        previous=None,
        request=None,
        now=NOW,
    )
    assert (data.action, data.reason_code) == ("defer", "CATALOG_ONLY_DATA_BLOCKED")
    assert (metadata.action, metadata.reason_code) == (
        "fetch",
        "REVISION_MISSING",
    )


def test_force_refresh_bypasses_freshness_and_stale_fallback_is_bounded() -> None:
    controller = MaterializationController()
    policy = _policy(freshness=3600, stale=7200)
    decision = controller.decide(
        policy=policy,
        plan=_plan(),
        previous=_revision(1),
        request={"execution_intent": "force_refresh"},
        now=NOW,
    )
    assert (decision.action, decision.reason_code) == (
        "fetch",
        "FORCE_REFRESH_REQUESTED",
    )
    assert controller.permits_stale_fallback(policy, _revision(7200), NOW) is True
    assert controller.permits_stale_fallback(policy, _revision(7201), NOW) is False
