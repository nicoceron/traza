"""Deterministic timeout-bounded health aggregation."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError
from datetime import UTC, datetime
from time import monotonic
from typing import Any

from cpdi_contracts import (
    DependencyCheck,
    DetailedHealthResponse,
    LivenessResponse,
    ReadinessResponse,
    StartupResponse,
)


class AggregatedHealthService:
    def __init__(
        self,
        release_id: str,
        contributors: tuple[Any, ...],
        clock: Any,
        *,
        timeout_seconds: float = 2.0,
    ) -> None:
        if not release_id:
            raise ValueError("HEALTH_RELEASE_ID_REQUIRED")
        if timeout_seconds <= 0 or timeout_seconds > 30:
            raise ValueError("HEALTH_TIMEOUT_INVALID")
        ordered = tuple(sorted(contributors, key=lambda item: item.name))
        if len({item.name for item in ordered}) != len(ordered):
            raise ValueError("HEALTH_CONTRIBUTOR_DUPLICATE")
        self._release_id = release_id
        self._contributors = ordered
        self._clock = clock
        self._timeout_seconds = timeout_seconds

    def _now(self) -> datetime:
        value = self._clock.now_utc() if hasattr(self._clock, "now_utc") else self._clock()
        return value.astimezone(UTC)

    def _check_one(self, contributor: Any) -> DependencyCheck:
        started = monotonic()
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cpdi-health")
        future = executor.submit(contributor.check)
        try:
            check = future.result(timeout=self._timeout_seconds)
            if check.name != contributor.name:
                return DependencyCheck(
                    name=contributor.name,
                    status="unavailable",
                    latency_ms=int((monotonic() - started) * 1000),
                    safe_code="HEALTH_NAME_MISMATCH",
                    checked_at=self._now(),
                )
            return check.model_copy(update={"latency_ms": int((monotonic() - started) * 1000)})
        except TimeoutError:
            future.cancel()
            return DependencyCheck(
                name=contributor.name,
                status="unavailable",
                latency_ms=int(self._timeout_seconds * 1000),
                safe_code="HEALTH_CHECK_TIMEOUT",
                checked_at=self._now(),
            )
        except Exception:
            return DependencyCheck(
                name=contributor.name,
                status="unavailable",
                latency_ms=int((monotonic() - started) * 1000),
                safe_code="HEALTH_CHECK_FAILED",
                checked_at=self._now(),
            )
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def _checks(self) -> list[DependencyCheck]:
        return [self._check_one(item) for item in self._contributors]

    def liveness(self) -> LivenessResponse:
        return LivenessResponse(status="ok", release_id=self._release_id, timestamp=self._now())

    def startup(self) -> StartupResponse:
        checks = self._checks()
        failed = any(
            check.status == "unavailable" and contributor.critical_for_startup
            for check, contributor in zip(checks, self._contributors, strict=True)
        )
        return StartupResponse(
            status="failed" if failed else "ready",
            release_id=self._release_id,
            checks=checks,
        )

    def readiness(self) -> ReadinessResponse:
        checks = self._checks()
        unavailable = [
            check
            for check, contributor in zip(checks, self._contributors, strict=True)
            if check.status == "unavailable" and contributor.critical_for_readiness
        ]
        degraded = sorted(
            check.name for check in checks if check.status in {"degraded", "disabled"}
        )
        return ReadinessResponse(
            ready=not unavailable,
            release_id=self._release_id,
            degraded_features=degraded,
            safe_codes=sorted({check.safe_code for check in unavailable if check.safe_code}),
        )

    def details(self) -> DetailedHealthResponse:
        checks = self._checks()
        startup_failed = any(
            check.status == "unavailable" and contributor.critical_for_startup
            for check, contributor in zip(checks, self._contributors, strict=True)
        )
        readiness_failed = [
            check
            for check, contributor in zip(checks, self._contributors, strict=True)
            if check.status == "unavailable" and contributor.critical_for_readiness
        ]
        return DetailedHealthResponse(
            live=self.liveness(),
            startup=StartupResponse(
                status="failed" if startup_failed else "ready",
                release_id=self._release_id,
                checks=checks,
            ),
            readiness=ReadinessResponse(
                ready=not readiness_failed,
                release_id=self._release_id,
                degraded_features=sorted(
                    check.name for check in checks if check.status in {"degraded", "disabled"}
                ),
                safe_codes=sorted(
                    {check.safe_code for check in readiness_failed if check.safe_code}
                ),
            ),
            dependencies=checks,
        )
