"""Runtime-only ingestion service bundle."""

from __future__ import annotations

from dataclasses import dataclass

from cpdi_ingest.dlt import DltAdapter
from cpdi_ingest.http import HostPolicyRegistry, ManagedHttpClient
from cpdi_ingest.raw import RawPreservationService
from cpdi_ingest.reconciliation import FetchReconciler
from cpdi_ingest.runners import DiscoveryRunner, SnapshotRunner


@dataclass(frozen=True)
class IngestionServices:
    http: ManagedHttpClient
    host_policies: HostPolicyRegistry
    raw_preservation: RawPreservationService
    discovery: DiscoveryRunner
    snapshots: SnapshotRunner
    reconciler: FetchReconciler
    dlt: DltAdapter


__all__ = ["IngestionServices"]
