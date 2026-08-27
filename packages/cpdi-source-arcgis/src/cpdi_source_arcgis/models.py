"""Value objects and metadata normalization for ArcGIS extraction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from cpdi_lakehouse import SpatialTransformResult

type ArcGisPaginationMode = Literal["object_id_batches", "stable_offset", "unsupported"]

_WKID_ALIASES = {
    102100: 3857,
    102113: 3857,
    900913: 3857,
}


def canonical_wkid(value: object) -> int | None:
    """Return an EPSG-equivalent WKID for numeric ArcGIS WKID values."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return _WKID_ALIASES.get(value, value) if value > 0 else None
    if isinstance(value, str) and value.isdigit():
        parsed = int(value)
        return _WKID_ALIASES.get(parsed, parsed) if parsed > 0 else None
    return None


def canonical_spatial_reference(value: object) -> tuple[str | None, tuple[str, ...]]:
    """Normalize one ArcGIS spatial-reference object without hiding contradictions."""
    if not isinstance(value, dict):
        return None, ("ARCGIS_CRS_MISSING",)
    wkid = canonical_wkid(value.get("wkid"))
    latest = canonical_wkid(value.get("latestWkid"))
    if wkid is not None and latest is not None and wkid != latest:
        return None, ("ARCGIS_CRS_CONTRADICTION",)
    selected = latest or wkid
    if selected is None:
        wkt = value.get("wkt")
        if isinstance(wkt, str) and wkt.strip():
            return None, ("ARCGIS_CRS_WKT_REVIEW_REQUIRED",)
        return None, ("ARCGIS_CRS_MISSING",)
    return f"EPSG:{selected}", ()


@dataclass(frozen=True, slots=True)
class ArcGisField:
    name: str
    field_type: str | None
    alias: str | None
    nullable: bool | None


@dataclass(frozen=True, slots=True)
class ArcGisLayerProfile:
    layer_id: int | None
    name: str | None
    resource_kind: Literal["arcgis_feature_layer", "arcgis_table"]
    geometry_type: str | None
    object_id_field: str | None
    fields: tuple[ArcGisField, ...]
    max_record_count: int
    supports_pagination: bool
    supports_order_by: bool
    query_formats: tuple[str, ...]
    capabilities: tuple[str, ...]
    source_crs: str | None
    crs_warning_codes: tuple[str, ...]
    extent: dict[str, Any] | None
    ogc_endpoints: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class ArcGisPage:
    part_id: str
    mode: ArcGisPaginationMode
    query: tuple[tuple[str, str], ...]
    expected_object_ids: tuple[str, ...]
    offset: int | None
    limit: int


@dataclass(frozen=True, slots=True)
class ArcGisPaginationProof:
    valid: bool
    mode: ArcGisPaginationMode
    expected_count: int | None
    observed_count: int
    unique_observed_count: int
    duplicate_object_ids: tuple[str, ...]
    missing_object_ids: tuple[str, ...]
    unexpected_object_ids: tuple[str, ...]
    non_monotonic_boundaries: tuple[tuple[str, str], ...]
    warning_codes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ArcGisAdaptiveDecision:
    retry: bool
    previous_batch_size: int
    next_batch_size: int
    warning_code: str | None


@dataclass(frozen=True, slots=True)
class ArcGisGeometryAssessment:
    feature_count: int
    geometry_count: int
    empty_geometry_count: int
    structurally_invalid_count: int
    geometry_types: tuple[str, ...]
    source_crs: str | None
    quarantined_ordinals: tuple[int, ...]
    warning_codes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ArcGisQuarantinedFeature:
    ordinal: int
    reason_code: str
    raw_feature_json: str


@dataclass(frozen=True, slots=True)
class ArcGisGeometryNormalization:
    raw_payload_sha256: str
    assessment: ArcGisGeometryAssessment
    result: SpatialTransformResult
    quarantine: tuple[ArcGisQuarantinedFeature, ...]


__all__ = [
    "ArcGisAdaptiveDecision",
    "ArcGisField",
    "ArcGisGeometryAssessment",
    "ArcGisGeometryNormalization",
    "ArcGisLayerProfile",
    "ArcGisPage",
    "ArcGisPaginationMode",
    "ArcGisPaginationProof",
    "ArcGisQuarantinedFeature",
    "canonical_spatial_reference",
    "canonical_wkid",
]
