"""Versioned DIVIPOLA, explicit crosswalks, and normalized geometry."""

from cpdi_geography.backbone import (
    BoundarySource,
    CanonicalGeographyBackbone,
    CanonicalGeographyBackboneBuilder,
    GeographyReconciliationIssue,
    PopulationObservation,
)
from cpdi_geography.city_build import (
    CityLayerStore,
    FeatureStager,
    MBTilesWriter,
    build_revision,
    derive_exposure,
    exposure_pairs,
)
from cpdi_geography.city_layers import (
    CITIES,
    H3_RESOLUTIONS,
    PROFILES,
    ArcGisSource,
    CityField,
    CityLayerSpec,
    layer_spec,
    layer_specs,
)
from cpdi_geography.city_population import PopulationJoinStager, reviewed_population_rows
from cpdi_geography.city_refresh import CityRefreshJournal
from cpdi_geography.city_service import CityGeoService
from cpdi_geography.contracts import GEOGRAPHY_APPROVED_VIEWS, GEOGRAPHY_TABLE_CONTRACTS
from cpdi_geography.crosswalk import GeographyCrosswalkService
from cpdi_geography.dane_profile import DaneMarketProfileProvider
from cpdi_geography.divipola_names import (
    DEPARTMENT_ALIASES,
    DIVIPOLA_RELATIVE_PATH,
    DIVIPOLA_SHA256,
    DIVIPOLA_VERSION,
    MUNICIPALITY_ALIASES,
    load_divipola_reference,
)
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
    "CITIES",
    "DEPARTMENT_ALIASES",
    "DIVIPOLA_RELATIVE_PATH",
    "DIVIPOLA_SHA256",
    "DIVIPOLA_VERSION",
    "GEOGRAPHY_APPROVED_VIEWS",
    "GEOGRAPHY_TABLE_CONTRACTS",
    "H3_RESOLUTIONS",
    "MUNICIPALITY_ALIASES",
    "PROFILES",
    "ArcGisSource",
    "ArtifactPublisher",
    "BoundaryChange",
    "BoundarySource",
    "CanonicalGeographyBackbone",
    "CanonicalGeographyBackboneBuilder",
    "CityField",
    "CityGeoService",
    "CityLayerSpec",
    "CityLayerStore",
    "CityRefreshJournal",
    "CrosswalkEdge",
    "DaneMarketProfileProvider",
    "DivipolaReferenceLoader",
    "FeatureStager",
    "GeographyCrosswalkService",
    "GeographyIdentifier",
    "GeographyReconciliationIssue",
    "GeographyReferenceBundle",
    "GeographyReferenceService",
    "GeographyResolver",
    "GeometryRevisionRecord",
    "GeometryService",
    "MBTilesWriter",
    "MetricProfileProvider",
    "PopulationJoinStager",
    "PopulationObservation",
    "build_revision",
    "derive_exposure",
    "exposure_pairs",
    "layer_spec",
    "layer_specs",
    "load_divipola_reference",
    "normalize_geography_text",
    "reviewed_population_rows",
]
