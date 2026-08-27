"""Raw-preserving ArcGIS interpretation and explicit geometry normalization."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any, Literal
from urllib.parse import urlsplit

import pyarrow as pa

from cpdi_contracts import (
    AssetAssertionCandidate,
    ContractViolation,
    DistributionCandidate,
    EvidenceRef,
    RawArtifactManifest,
    SourceInterpretation,
    SourcePureDependencies,
    SpatialTransformPlan,
    canonical_json_hash,
)
from cpdi_lakehouse import SpatialRuntime
from cpdi_source_arcgis.contracts import ARCGIS_SOURCE_SYSTEM_ID
from cpdi_source_arcgis.models import (
    ArcGisGeometryAssessment,
    ArcGisGeometryNormalization,
    ArcGisLayerProfile,
    ArcGisQuarantinedFeature,
)


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _coordinates_valid(value: object, *, depth: int = 0) -> bool:
    if depth > 8 or not isinstance(value, list) or not value:
        return False
    if all(isinstance(item, int | float) and not isinstance(item, bool) for item in value):
        return len(value) >= 2
    return all(_coordinates_valid(item, depth=depth + 1) for item in value)


def _geometry_valid(geometry: object) -> bool:
    if not isinstance(geometry, Mapping):
        return False
    if isinstance(geometry.get("type"), str):
        return _coordinates_valid(geometry.get("coordinates"))
    if all(isinstance(geometry.get(axis), int | float) for axis in ("x", "y")):
        return True
    for key in ("points", "paths", "rings"):
        if key in geometry:
            return _coordinates_valid(geometry.get(key))
    return False


def _feature_geometry(feature: Mapping[str, Any]) -> object:
    return feature.get("geometry")


def _geometry_type(geometry: object) -> str | None:
    if not isinstance(geometry, Mapping):
        return None
    if isinstance(geometry.get("type"), str):
        return str(geometry["type"])
    if "x" in geometry and "y" in geometry:
        return "Point"
    if "points" in geometry:
        return "MultiPoint"
    if "paths" in geometry:
        return "MultiLineString"
    if "rings" in geometry:
        return "Polygon"
    return None


def _number(value: object) -> str:
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ValueError("coordinate is not numeric")
    return format(value, ".15g")


def _position(value: object) -> str:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes) or len(value) < 2:
        raise ValueError("position is invalid")
    return " ".join(_number(item) for item in value[:3])


def _line(value: object) -> str:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        raise ValueError("line is invalid")
    return ", ".join(_position(item) for item in value)


def _polygon(value: object) -> str:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        raise ValueError("polygon is invalid")
    return ", ".join(f"({_line(ring)})" for ring in value)


def _geojson_wkt(geometry: Mapping[str, Any]) -> str:
    geometry_type = str(geometry.get("type") or "")
    coordinates = geometry.get("coordinates")
    if geometry_type == "Point":
        return f"POINT ({_position(coordinates)})"
    if geometry_type == "MultiPoint":
        if not isinstance(coordinates, Sequence) or isinstance(coordinates, str | bytes):
            raise ValueError("multipoint is invalid")
        return "MULTIPOINT (" + ", ".join(f"({_position(item)})" for item in coordinates) + ")"
    if geometry_type == "LineString":
        return f"LINESTRING ({_line(coordinates)})"
    if geometry_type == "MultiLineString":
        if not isinstance(coordinates, Sequence) or isinstance(coordinates, str | bytes):
            raise ValueError("multiline is invalid")
        return "MULTILINESTRING (" + ", ".join(f"({_line(line)})" for line in coordinates) + ")"
    if geometry_type == "Polygon":
        return f"POLYGON ({_polygon(coordinates)})"
    if geometry_type == "MultiPolygon":
        if not isinstance(coordinates, Sequence) or isinstance(coordinates, str | bytes):
            raise ValueError("multipolygon is invalid")
        return (
            "MULTIPOLYGON (" + ", ".join(f"({_polygon(polygon)})" for polygon in coordinates) + ")"
        )
    raise ValueError("unsupported GeoJSON geometry type")


def _geometry_wkt(geometry: object) -> str | None:
    if not isinstance(geometry, Mapping):
        return None
    try:
        if isinstance(geometry.get("type"), str):
            return _geojson_wkt(geometry)
        if "x" in geometry and "y" in geometry:
            return f"POINT ({_number(geometry['x'])} {_number(geometry['y'])})"
        if "points" in geometry:
            points = geometry["points"]
            if not isinstance(points, Sequence) or isinstance(points, str | bytes):
                return None
            return "MULTIPOINT (" + ", ".join(f"({_position(item)})" for item in points) + ")"
        if "paths" in geometry:
            paths = geometry["paths"]
            if not isinstance(paths, Sequence) or isinstance(paths, str | bytes):
                return None
            return "MULTILINESTRING (" + ", ".join(f"({_line(path)})" for path in paths) + ")"
        if "rings" in geometry:
            return f"POLYGON ({_polygon(geometry['rings'])})"
    except (KeyError, TypeError, ValueError):
        return None
    return None


class ArcGisInterpreter:
    """Interpret immutable responses and keep raw bytes ahead of spatial transforms."""

    def __init__(self, dependencies: SourcePureDependencies) -> None:
        self._dependencies = dependencies

    def interpret(self, manifest: RawArtifactManifest) -> SourceInterpretation:
        if manifest.source_system_id != ARCGIS_SOURCE_SYSTEM_ID:
            raise ValueError("manifest does not belong to ArcGIS")
        url = str(manifest.http.final_url)
        path = urlsplit(url).path
        is_query = path.rstrip("/").endswith("/query")
        is_ogc = path.endswith("/WFSServer") or path.endswith("/WMSServer")
        evidence = EvidenceRef(
            evidence_id=f"arcgis-revision-{manifest.revision_id}",
            evidence_type="source_revision",
            object_id=str(manifest.asset_id),
            source_revision_id=manifest.revision_id,
            label="Immutable ArcGIS raw revision",
            access_class=manifest.access_class,
            as_of=manifest.retrieved_at,
            uri=f"object://{manifest.body.bucket}/{manifest.body.key.root}",
        )
        if is_query:
            role = "geometry"
            format_name = (
                "geojson"
                if manifest.body.content_type and "geo+json" in manifest.body.content_type
                else "arcgis-feature-json"
            )
            parser_ids = ["cpdi.arcgis.feature.raw.v1"]
        elif is_ogc:
            role = "metadata"
            format_name = "ogc-capabilities"
            parser_ids = ["cpdi.arcgis.service.v1"]
        else:
            role = "metadata"
            format_name = "arcgis-rest-json"
            parser_ids = [
                "cpdi.arcgis.layer.v1"
                if path.rstrip("/").split("/")[-1].isdigit()
                else "cpdi.arcgis.service.v1"
            ]
        distribution_seed = {"revision": str(manifest.revision_id), "url": url}
        distribution = DistributionCandidate(
            distribution_id=f"dist-{canonical_json_hash(distribution_seed)[:32]}",
            url=manifest.http.final_url,
            role=role,
            media_type=manifest.body.content_type,
            format=format_name,
            access_class=manifest.access_class,
            object_ref=manifest.body,
        )
        assertions = [
            AssetAssertionCandidate(
                field_path="/source/arcgis/external_id",
                value=manifest.external_id,
                assertion_type="SOURCE",
                confidence=1.0,
                evidence=[evidence],
            ),
            AssetAssertionCandidate(
                field_path="/source/arcgis/raw_body_sha256",
                value=manifest.body.sha256.hex_digest,
                assertion_type="SOURCE",
                confidence=1.0,
                evidence=[evidence],
            ),
        ]
        warnings = []
        if is_query:
            warnings.append("ARCGIS_RAW_FEATURE_PAYLOAD_PRESERVED")
            warnings.append("ARCGIS_GEOMETRY_REQUIRES_P06_VALIDATION")
        if manifest.http.status_code != 200:
            warnings.append("ARCGIS_RESPONSE_ERROR_PRESERVED")
        return SourceInterpretation(
            asset_id=manifest.asset_id,
            revision_id=manifest.revision_id,
            assertions=assertions,
            distributions=[distribution],
            relations=[],
            documents=[],
            parser_contract_ids=parser_ids,
            warning_codes=warnings,
        )

    @staticmethod
    def assess_feature_payload(
        payload: Mapping[str, Any], profile: ArcGisLayerProfile
    ) -> ArcGisGeometryAssessment:
        features = payload.get("features")
        if not isinstance(features, list):
            raise ContractViolation(
                "ArcGIS feature payload has no feature list.", code="ARCGIS_FEATURES_MISSING"
            )
        empty: list[int] = []
        invalid: list[int] = []
        geometry_types: set[str] = set()
        geometry_count = 0
        for ordinal, feature in enumerate(features):
            if not isinstance(feature, Mapping):
                invalid.append(ordinal)
                continue
            geometry = _feature_geometry(feature)
            if geometry is None:
                empty.append(ordinal)
                continue
            geometry_count += 1
            kind = _geometry_type(geometry)
            if kind:
                geometry_types.add(kind)
            if not _geometry_valid(geometry):
                invalid.append(ordinal)
        warnings: list[str] = list(profile.crs_warning_codes)
        if empty:
            warnings.append("ARCGIS_EMPTY_GEOMETRY")
        if invalid:
            warnings.append("ARCGIS_STRUCTURALLY_INVALID_GEOMETRY")
        if payload.get("exceededTransferLimit") is True:
            warnings.append("ARCGIS_TRANSFER_LIMIT_EXCEEDED")
        return ArcGisGeometryAssessment(
            feature_count=len(features),
            geometry_count=geometry_count,
            empty_geometry_count=len(empty),
            structurally_invalid_count=len(invalid),
            geometry_types=tuple(sorted(geometry_types)),
            source_crs=profile.source_crs,
            quarantined_ordinals=tuple(sorted({*empty, *invalid})),
            warning_codes=tuple(dict.fromkeys(warnings)),
        )

    def normalize_features(
        self,
        payload: Mapping[str, Any],
        profile: ArcGisLayerProfile,
        spatial: SpatialRuntime,
        *,
        repair_mode: Literal["none", "make_valid", "reject_invalid"] = "reject_invalid",
    ) -> ArcGisGeometryNormalization:
        """Normalize through P06 while retaining raw payload and rejected feature evidence."""
        if "ARCGIS_CRS_CONTRADICTION" in profile.crs_warning_codes:
            raise ContractViolation(
                "Contradictory ArcGIS CRS metadata cannot be normalized silently.",
                code="ARCGIS_CRS_CONTRADICTION",
            )
        if not profile.source_crs:
            raise ContractViolation(
                "ArcGIS source CRS is required for geometry normalization.",
                code="ARCGIS_CRS_REQUIRED",
            )
        assessment = self.assess_feature_payload(payload, profile)
        features = payload.get("features")
        if not isinstance(features, list):
            raise ContractViolation(
                "ArcGIS feature payload has no feature list.", code="ARCGIS_FEATURES_MISSING"
            )
        rows: list[dict[str, object]] = []
        raw_by_ordinal: dict[int, str] = {}
        pre_quarantine: dict[int, str] = {}
        for ordinal, feature in enumerate(features):
            raw = _canonical_json(feature)
            raw_by_ordinal[ordinal] = raw
            if not isinstance(feature, Mapping):
                pre_quarantine[ordinal] = "ARCGIS_FEATURE_NOT_OBJECT"
                continue
            geometry = _feature_geometry(feature)
            wkt = _geometry_wkt(geometry)
            if geometry is None:
                pre_quarantine[ordinal] = "ARCGIS_EMPTY_GEOMETRY"
            elif wkt is None:
                pre_quarantine[ordinal] = "ARCGIS_STRUCTURALLY_INVALID_GEOMETRY"
            attributes = feature.get("properties")
            if not isinstance(attributes, Mapping):
                attributes = feature.get("attributes")
            if not isinstance(attributes, Mapping):
                attributes = {}
            rows.append(
                {
                    "__cpdi_feature_ordinal": ordinal,
                    "__cpdi_feature_id": (
                        str(feature.get("id")) if feature.get("id") is not None else None
                    ),
                    "__cpdi_attributes_json": _canonical_json(dict(attributes)),
                    "__cpdi_raw_feature_json": raw,
                    "__cpdi_geometry_wkt": wkt,
                }
            )
        if not rows:
            raise ContractViolation(
                "ArcGIS payload has no object features to normalize.",
                code="ARCGIS_NO_FEATURE_OBJECTS",
            )
        table = pa.Table.from_pylist(rows)
        result = spatial.normalize_to_epsg4326(
            table,
            SpatialTransformPlan(
                geometry_column="__cpdi_geometry_wkt",
                source_crs=profile.source_crs,
                repair_mode=repair_mode,
                retain_source_geometry=True,
            ),
        )
        survivors = {
            int(value)
            for value in result.table.column("__cpdi_feature_ordinal").to_pylist()
            if value is not None
        }
        quarantine: list[ArcGisQuarantinedFeature] = []
        for ordinal, raw in sorted(raw_by_ordinal.items()):
            if ordinal in survivors:
                continue
            quarantine.append(
                ArcGisQuarantinedFeature(
                    ordinal=ordinal,
                    reason_code=pre_quarantine.get(ordinal, "ARCGIS_INVALID_GEOMETRY"),
                    raw_feature_json=raw,
                )
            )
        raw_payload = _canonical_json(dict(payload)).encode("utf-8")
        return ArcGisGeometryNormalization(
            raw_payload_sha256=hashlib.sha256(raw_payload).hexdigest(),
            assessment=assessment,
            result=result,
            quarantine=tuple(quarantine),
        )


def build_interpreter(dependencies: SourcePureDependencies) -> ArcGisInterpreter:
    return ArcGisInterpreter(dependencies)


__all__ = ["ArcGisInterpreter", "build_interpreter"]
