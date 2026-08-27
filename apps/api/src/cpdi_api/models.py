"""Runtime-only API composition contracts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ApiServices:
    """The exact service-only dependency container frozen for R1."""

    catalog: Any
    application_state: Any
    quality: Any
    geographies: Any
    geometry: Any
    entities: Any
    metric_registry: Any
    metrics: Any
    documents: Any
    queries: Any
    report_drafts: Any
    reports: Any
    agents: Any
    health: Any
    logger: Any


__all__ = ["ApiServices"]
