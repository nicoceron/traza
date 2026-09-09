"""Dagster orchestration composition for CPDI R1."""

from cpdi_orchestration.callbacks import SignedReportStateCallbackClient
from cpdi_orchestration.company_counterparty import (
    BoundedSocrataResponse,
    CompanyCounterpartyRequest,
    QualityDecision,
    SourceEvidenceReceipt,
    SourceFetchRequest,
    load_activation_policy,
    run_company_counterparty,
)
from cpdi_orchestration.definitions import build_definitions, defs, validate_definitions_loadable
from cpdi_orchestration.models import (
    CONCURRENCY_POOLS,
    ORCHESTRATION_CONTRACT_VERSION,
    IngestionServices,
    OrchestrationResources,
)
from cpdi_orchestration.snapshot import export_graph_snapshot, graph_snapshot


def load_configured_resources(*args, **kwargs):
    """Compose the configured runtime only when an operator explicitly requests it."""
    from cpdi_orchestration.runtime import load_configured_resources as load

    return load(*args, **kwargs)


def runtime_table_contracts():
    """Return the producer-owned qualified table contracts for release validation."""
    from cpdi_orchestration.runtime import _runtime_contracts

    return _runtime_contracts()


__all__ = [
    "CONCURRENCY_POOLS",
    "ORCHESTRATION_CONTRACT_VERSION",
    "BoundedSocrataResponse",
    "CompanyCounterpartyRequest",
    "IngestionServices",
    "OrchestrationResources",
    "QualityDecision",
    "SignedReportStateCallbackClient",
    "SourceEvidenceReceipt",
    "SourceFetchRequest",
    "build_definitions",
    "defs",
    "export_graph_snapshot",
    "graph_snapshot",
    "load_activation_policy",
    "load_configured_resources",
    "run_company_counterparty",
    "runtime_table_contracts",
    "validate_definitions_loadable",
]
