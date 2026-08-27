"""Bounded operational query facade with a fixed, non-SQL public vocabulary."""

from __future__ import annotations

from typing import Any

from cpdi_observability.logging import redact_observability_value

OPERATIONAL_QUERIES = (
    "agent_usage",
    "anomalies",
    "coverage",
    "failures",
    "freshness",
    "reports",
    "search_snapshot",
    "writers",
)


class OperationalStatusService:
    def __init__(self, provider: Any) -> None:
        self._provider = provider

    def get(self, name: str) -> dict[str, Any]:
        if name not in OPERATIONAL_QUERIES:
            raise ValueError("OPERATIONAL_QUERY_NOT_APPROVED")
        try:
            result = self._provider.query(name)
        except Exception:
            return {"name": name, "status": "unavailable", "safe_code": "STATUS_QUERY_FAILED"}
        return {
            "name": name,
            "status": "ok",
            "data": redact_observability_value(result),
        }

    def all(self) -> list[dict[str, Any]]:
        return [self.get(name) for name in OPERATIONAL_QUERIES]
