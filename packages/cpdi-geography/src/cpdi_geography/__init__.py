"""Versioned DIVIPOLA, explicit crosswalks, and normalized geometry."""

from cpdi_geography.backbone import (
    BoundarySource,
    CanonicalGeographyBackbone,
    CanonicalGeographyBackboneBuilder,
    GeographyReconciliationIssue,
    PopulationObservation,
)
from cpdi_geography.contracts import GEOGRAPHY_APPROVED_VIEWS, GEOGRAPHY_TABLE_CONTRACTS
from cpdi_geography.crosswalk import GeographyCrosswalkService
from cpdi_geography.dane_profile import DaneMarketProfileProvider
from cpdi_geography.geometry import GeometryService
from cpdi_geography.loader import DivipolaReferenceLoader, GeographyReferenceBundle
from cpdi_geography.models import (
    ArtifactPublisher,
    BoundaryChange,
    CrosswalkEdge,
    GeographyIdentifier,
    GeometryRevisionRecord,
    MetricProfileProvider,
)
from cpdi_geography.repository import GeographyReferenceService, normalize_geography_text
from cpdi_geography.resolver import GeographyResolver

__all__ = [
    "GEOGRAPHY_APPROVED_VIEWS",
    "GEOGRAPHY_TABLE_CONTRACTS",
    "ArtifactPublisher",
    "BoundaryChange",
    "BoundarySource",
    "CanonicalGeographyBackbone",
    "CanonicalGeographyBackboneBuilder",
    "CrosswalkEdge",
    "DaneMarketProfileProvider",
    "DivipolaReferenceLoader",
    "GeographyCrosswalkService",
    "GeographyIdentifier",
    "GeographyReconciliationIssue",
    "GeographyReferenceBundle",
    "GeographyReferenceService",
    "GeographyResolver",
    "GeometryRevisionRecord",
    "GeometryService",
    "MetricProfileProvider",
    "PopulationObservation",
    "normalize_geography_text",
]
