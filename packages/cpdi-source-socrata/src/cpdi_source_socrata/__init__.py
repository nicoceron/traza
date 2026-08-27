"""Pure Socrata connector plans for the Colombian public-data platform."""

from cpdi_source_socrata.contracts import (
    HOST_POLICY_REQUIREMENTS,
    SOCRATA_HOST_POLICY_ID,
    SOCRATA_ORCHESTRATION_DESCRIPTOR,
    SOCRATA_SOURCE_DESCRIPTOR,
    SOCRATA_SOURCE_SYSTEM_ID,
    SOCRATA_TABLE_CONTRACTS,
    SOURCE_DESCRIPTOR,
    TABLE_CONTRACTS,
)
from cpdi_source_socrata.discovery import (
    SocrataDiscoverer,
    build_discoverer,
    classify_catalog_record,
    external_identity,
    is_socrata_id,
    normalize_domain,
    split_external_identity,
)
from cpdi_source_socrata.interpretation import SocrataInterpreter, build_interpreter
from cpdi_source_socrata.models import SocrataPaginationProof
from cpdi_source_socrata.planning import (
    SocrataPaginationStrategy,
    SocrataSnapshotPlanner,
    build_snapshot_planner,
)

__all__ = [
    "HOST_POLICY_REQUIREMENTS",
    "SOCRATA_HOST_POLICY_ID",
    "SOCRATA_ORCHESTRATION_DESCRIPTOR",
    "SOCRATA_SOURCE_DESCRIPTOR",
    "SOCRATA_SOURCE_SYSTEM_ID",
    "SOCRATA_TABLE_CONTRACTS",
    "SOURCE_DESCRIPTOR",
    "TABLE_CONTRACTS",
    "SocrataDiscoverer",
    "SocrataInterpreter",
    "SocrataPaginationProof",
    "SocrataPaginationStrategy",
    "SocrataSnapshotPlanner",
    "build_discoverer",
    "build_interpreter",
    "build_snapshot_planner",
    "classify_catalog_record",
    "external_identity",
    "is_socrata_id",
    "normalize_domain",
    "split_external_identity",
]
