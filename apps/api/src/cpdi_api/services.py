"""Small framework-owned services used at the HTTP boundary."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from cpdi_contracts import (
    DependencyCheck,
    DetailedHealthResponse,
    LivenessResponse,
    ReadinessResponse,
    StartupResponse,
)


def _now(clock: Any) -> datetime:
    value = clock.now_utc() if hasattr(clock, "now_utc") else clock()
    if value.tzinfo is None:
        raise ValueError("HEALTH_CLOCK_MUST_BE_TIMEZONE_AWARE")
    return value.astimezone(UTC)


class StaticHealthService:
    """Truthful health aggregation over declared dependency contributors."""

    def __init__(self, release_id: str, clock: Any, contributors: tuple[Any, ...] = ()) -> None:
        self._release_id = release_id
        self._clock = clock
        self._contributors = contributors

    def _checks(self) -> list[DependencyCheck]:
        checks: list[DependencyCheck] = []
        for contributor in self._contributors:
            try:
                checks.append(contributor.check())
            except Exception:
                checks.append(
                    DependencyCheck(
                        name=contributor.name,
                        status="unavailable",
                        safe_code="HEALTH_CHECK_FAILED",
                        checked_at=_now(self._clock),
                    )
                )
        return checks

    def liveness(self) -> LivenessResponse:
        return LivenessResponse(
            status="ok", release_id=self._release_id, timestamp=_now(self._clock)
        )

    def startup(self) -> StartupResponse:
        checks = self._checks()
        failed = any(
            item.status == "unavailable" and contributor.critical_for_startup
            for item, contributor in zip(checks, self._contributors, strict=True)
        )
        return StartupResponse(
            status="failed" if failed else "ready",
            release_id=self._release_id,
            checks=checks,
        )

    def readiness(self) -> ReadinessResponse:
        checks = self._checks()
        unavailable = [
            item
            for item, contributor in zip(checks, self._contributors, strict=True)
            if item.status == "unavailable" and contributor.critical_for_readiness
        ]
        degraded = [item.name for item in checks if item.status in {"degraded", "disabled"}]
        return ReadinessResponse(
            ready=not unavailable,
            release_id=self._release_id,
            degraded_features=sorted(degraded),
            safe_codes=sorted({item.safe_code for item in unavailable if item.safe_code}),
        )

    def details(self) -> DetailedHealthResponse:
        dependencies = self._checks()
        return DetailedHealthResponse(
            live=self.liveness(),
            startup=self.startup(),
            readiness=self.readiness(),
            dependencies=dependencies,
        )


__all__ = ["StaticHealthService"]
