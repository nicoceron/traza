"""P23 fixtures."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest

from cpdi_contracts import DependencyCheck

NOW = datetime(2026, 8, 27, 15, tzinfo=UTC)


class FixedClock:
    def now_utc(self) -> datetime:
        return NOW


@dataclass
class Contributor:
    name: str
    status: str = "ok"
    critical_for_startup: bool = True
    critical_for_readiness: bool = True
    safe_code: str | None = None
    error: Exception | None = None

    def check(self) -> DependencyCheck:
        if self.error is not None:
            raise self.error
        return DependencyCheck(
            name=self.name,
            status=self.status,
            safe_code=self.safe_code,
            checked_at=NOW,
        )


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock()


@pytest.fixture
def contributor_factory() -> Any:
    return Contributor
