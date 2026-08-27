"""Health aggregation truth-table tests."""

from __future__ import annotations

import time
from typing import Any

import pytest

from cpdi_contracts import DependencyCheck
from cpdi_observability import AggregatedHealthService


def test_contributors_are_deterministically_ordered(clock: Any, contributor_factory: Any) -> None:
    service = AggregatedHealthService(
        "r1", (contributor_factory("zeta"), contributor_factory("alpha")), clock
    )
    assert [item.name for item in service.details().dependencies] == ["alpha", "zeta"]


def test_critical_failure_makes_startup_and_readiness_false(
    clock: Any, contributor_factory: Any
) -> None:
    service = AggregatedHealthService(
        "r1",
        (contributor_factory("catalog", status="unavailable", safe_code="CATALOG_DOWN"),),
        clock,
    )
    assert service.startup().status == "failed"
    readiness = service.readiness()
    assert readiness.ready is False
    assert readiness.safe_codes == ["CATALOG_DOWN"]
    assert service.liveness().status == "ok"


def test_optional_disabled_agent_does_not_block_readiness(
    clock: Any, contributor_factory: Any
) -> None:
    service = AggregatedHealthService(
        "r1",
        (
            contributor_factory(
                "agent", status="disabled", critical_for_startup=False, critical_for_readiness=False
            ),
            contributor_factory("catalog"),
        ),
        clock,
    )
    readiness = service.readiness()
    assert readiness.ready is True
    assert readiness.degraded_features == ["agent"]


def test_optional_unavailable_dependency_does_not_block_readiness(
    clock: Any, contributor_factory: Any
) -> None:
    service = AggregatedHealthService(
        "r1",
        (contributor_factory("optional", status="unavailable", critical_for_readiness=False),),
        clock,
    )
    assert service.readiness().ready is True


def test_contributor_exception_is_safe(clock: Any, contributor_factory: Any) -> None:
    service = AggregatedHealthService(
        "r1", (contributor_factory("broken", error=RuntimeError("secret internals")),), clock
    )
    result = service.details()
    assert result.readiness.ready is False
    assert result.dependencies[0].safe_code == "HEALTH_CHECK_FAILED"
    assert "secret internals" not in result.model_dump_json()


def test_timeout_is_bounded_and_safe(clock: Any) -> None:
    class Slow:
        name = "slow"
        critical_for_startup = True
        critical_for_readiness = True

        def check(self) -> DependencyCheck:
            time.sleep(0.1)
            raise AssertionError("late result must be ignored")

    service = AggregatedHealthService("r1", (Slow(),), clock, timeout_seconds=0.01)
    started = time.monotonic()
    result = service.readiness()
    assert time.monotonic() - started < 0.08
    assert result.ready is False
    assert result.safe_codes == ["HEALTH_CHECK_TIMEOUT"]


def test_name_mismatch_fails_closed(clock: Any) -> None:
    class Mismatch:
        name = "declared"
        critical_for_startup = True
        critical_for_readiness = True

        def check(self) -> DependencyCheck:
            return DependencyCheck(name="other", status="ok", checked_at=clock.now_utc())

    result = AggregatedHealthService("r1", (Mismatch(),), clock).details()
    assert result.dependencies[0].safe_code == "HEALTH_NAME_MISMATCH"
    assert result.readiness.ready is False


def test_duplicate_names_and_invalid_timeout_are_rejected(
    clock: Any, contributor_factory: Any
) -> None:
    with pytest.raises(ValueError, match="HEALTH_CONTRIBUTOR_DUPLICATE"):
        AggregatedHealthService(
            "r1", (contributor_factory("same"), contributor_factory("same")), clock
        )
    with pytest.raises(ValueError, match="HEALTH_TIMEOUT_INVALID"):
        AggregatedHealthService("r1", (), clock, timeout_seconds=0)
