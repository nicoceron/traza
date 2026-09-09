"""Pure DANE ArcGIS/OGC directory, snapshot, and geometry connector."""

from cpdi_source_arcgis.contracts import (
    ARCGIS_HOST_POLICY_ID,
    ARCGIS_ORCHESTRATION_DESCRIPTOR,
    ARCGIS_SOURCE_DESCRIPTOR,
    ARCGIS_SOURCE_SYSTEM_ID,
    ARCGIS_TABLE_CONTRACTS,
    HOST_POLICY_REQUIREMENTS,
    SOURCE_DESCRIPTOR,
    TABLE_CONTRACTS,
)
from cpdi_source_arcgis.discovery import (
    ArcGisDiscoverer,
    arcgis_external_identity,
    build_discoverer,
    normalize_arcgis_seed,
)
from cpdi_source_arcgis.interpretation import ArcGisInterpreter, build_interpreter
from cpdi_source_arcgis.metadata import layer_profile
from cpdi_source_arcgis.models import (
    ArcGisAdaptiveDecision,
    ArcGisField,
    ArcGisGeometryAssessment,
    ArcGisGeometryNormalization,
    ArcGisLayerProfile,
    ArcGisPage,
    ArcGisPaginationMode,
    ArcGisPaginationProof,
    ArcGisQuarantinedFeature,
)
from cpdi_source_arcgis.planning import (
    ArcGisPaginationStrategy,
    ArcGisSnapshotPlanner,
    build_snapshot_planner,
)

__all__ = [
    "ARCGIS_HOST_POLICY_ID",
    "ARCGIS_ORCHESTRATION_DESCRIPTOR",
    "ARCGIS_SOURCE_DESCRIPTOR",
    "ARCGIS_SOURCE_SYSTEM_ID",
    "ARCGIS_TABLE_CONTRACTS",
    "HOST_POLICY_REQUIREMENTS",
    "SOURCE_DESCRIPTOR",
    "TABLE_CONTRACTS",
    "ArcGisAdaptiveDecision",
    "ArcGisDiscoverer",
    "ArcGisField",
    "ArcGisGeometryAssessment",
    "ArcGisGeometryNormalization",
    "ArcGisInterpreter",
    "ArcGisLayerProfile",
    "ArcGisPage",
    "ArcGisPaginationMode",
    "ArcGisPaginationProof",
    "ArcGisPaginationStrategy",
    "ArcGisQuarantinedFeature",
    "ArcGisSnapshotPlanner",
    "arcgis_external_identity",
    "build_discoverer",
    "build_interpreter",
    "build_snapshot_planner",
    "layer_profile",
    "normalize_arcgis_seed",
]
