"""Frozen runtime resource and orchestration policy records."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

ORCHESTRATION_CONTRACT_VERSION = "1.0"

CONCURRENCY_POOLS = {
    "http_host/<normalized-host>": "HostPolicy",
    "cpu_parser": "VPS profile",
    "catalog_writer": 1,
    "ducklake_writer": 1,
    "lance_writer": 1,
    "report_renderer": 1,
    "openai_agent": 2,
}

REQUIRED_RUN_TAGS = (
    "cpdi/release_id",
    "cpdi/package_id",
    "cpdi/trace_id",
    "cpdi/request_id",
    "cpdi/source_system_id",
    "cpdi/asset_id",
    "cpdi/revision_id",
    "cpdi/report_id",
    "cpdi/idempotency_key_hash",
)


@dataclass(frozen=True, slots=True)
class IngestionServices:
    http: Any
    host_policies: Any
    raw_preservation: Any
    discovery: Any
    snapshots: Any
    reconciler: Any
    dlt: Any


@dataclass(frozen=True, slots=True)
class OrchestrationResources:
    object_store: Any
    catalog_state: Any
    pending_reports: Any
    report_callbacks: Any
    lake_reader_factory: Any
    lake_commit: Any
    lake_migrations: Any
    ingestion: IngestionServices
    parsers: Any
    quality: Any
    geography: Any
    metrics: Any
    search_builder: Any
    reports: Any
    logger: Any


class UnconfiguredService:
    """Loadable placeholder that fails closed if an operator executes it."""

    def __init__(self, name: str) -> None:
        self.name = name

    def run_stage(self, stage: str, payload: dict[str, Any]) -> Any:
        del payload
        raise RuntimeError(f"ORCHESTRATION_SERVICE_UNCONFIGURED:{self.name}:{stage}")


def unconfigured_resources() -> OrchestrationResources:
    placeholder = UnconfiguredService("runtime")
    ingestion = IngestionServices(
        http=placeholder,
        host_policies=placeholder,
        raw_preservation=placeholder,
        discovery=placeholder,
        snapshots=placeholder,
        reconciler=placeholder,
        dlt=placeholder,
    )
    return OrchestrationResources(
        object_store=placeholder,
        catalog_state=placeholder,
        pending_reports=placeholder,
        report_callbacks=placeholder,
        lake_reader_factory=placeholder,
        lake_commit=placeholder,
        lake_migrations=placeholder,
        ingestion=ingestion,
        parsers=placeholder,
        quality=placeholder,
        geography=placeholder,
        metrics=placeholder,
        search_builder=placeholder,
        reports=placeholder,
        logger=placeholder,
    )


__all__ = [
    "CONCURRENCY_POOLS",
    "ORCHESTRATION_CONTRACT_VERSION",
    "REQUIRED_RUN_TAGS",
    "IngestionServices",
    "OrchestrationResources",
    "UnconfiguredService",
    "unconfigured_resources",
]
