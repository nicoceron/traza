"""Deterministic ArcGIS metadata interpretation shared by discovery and planning."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from cpdi_source_arcgis.models import (
    ArcGisField,
    ArcGisLayerProfile,
    canonical_spatial_reference,
)


def _tokens(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        return tuple(sorted({item.strip() for item in value.split(",") if item.strip()}))
    if isinstance(value, list):
        return tuple(sorted({str(item).strip() for item in value if str(item).strip()}))
    return ()


def advertised_ogc_endpoints(
    service_url: str, metadata: Mapping[str, Any]
) -> tuple[tuple[str, str], ...]:
    """Derive GetCapabilities endpoints only from explicitly advertised interfaces."""
    interfaces = {
        token.casefold()
        for field in ("supportedInterfaces", "supportedExtensions")
        for token in _tokens(metadata.get(field))
    }
    if not interfaces:
        return ()
    parsed = urlsplit(service_url)
    service_path = parsed.path.replace("/rest/services/", "/services/", 1).rstrip("/")
    endpoints: list[tuple[str, str]] = []
    if any(token in {"wfs", "wfsserver"} for token in interfaces):
        endpoints.append(
            (
                "WFS",
                urlunsplit(
                    (
                        parsed.scheme,
                        parsed.netloc,
                        f"{service_path}/WFSServer",
                        "service=WFS&request=GetCapabilities",
                        "",
                    )
                ),
            )
        )
    if any(token in {"wms", "wmsserver"} for token in interfaces):
        endpoints.append(
            (
                "WMS",
                urlunsplit(
                    (
                        parsed.scheme,
                        parsed.netloc,
                        f"{service_path}/WMSServer",
                        "service=WMS&request=GetCapabilities",
                        "",
                    )
                ),
            )
        )
    return tuple(endpoints)


def layer_profile(
    metadata: Mapping[str, Any], *, service_url: str = "https://invalid.example/"
) -> ArcGisLayerProfile:
    """Capture fields, capabilities, limits, geometry, and non-silent CRS state."""
    fields: list[ArcGisField] = []
    raw_fields = metadata.get("fields")
    if isinstance(raw_fields, list):
        for field in raw_fields:
            if not isinstance(field, Mapping) or not str(field.get("name") or "").strip():
                continue
            nullable = field.get("nullable")
            fields.append(
                ArcGisField(
                    name=str(field["name"]),
                    field_type=str(field.get("type")) if field.get("type") is not None else None,
                    alias=str(field.get("alias")) if field.get("alias") is not None else None,
                    nullable=nullable if isinstance(nullable, bool) else None,
                )
            )
    oid = metadata.get("objectIdField") or metadata.get("objectIdFieldName")
    if not oid:
        oid = next(
            (field.name for field in fields if field.field_type == "esriFieldTypeOID"),
            None,
        )
    advanced = metadata.get("advancedQueryCapabilities")
    advanced = advanced if isinstance(advanced, Mapping) else {}
    raw_max = metadata.get("maxRecordCount", 1_000)
    max_record_count = raw_max if isinstance(raw_max, int) and raw_max > 0 else 1_000
    query_formats = _tokens(metadata.get("supportedQueryFormats"))
    capabilities = _tokens(metadata.get("capabilities"))
    geometry_type = metadata.get("geometryType")
    raw_type = str(metadata.get("type") or "")
    resource_kind = (
        "arcgis_table"
        if "table" in raw_type.casefold() or not geometry_type
        else "arcgis_feature_layer"
    )

    candidates: list[str] = []
    crs_warnings: list[str] = []
    references = [metadata.get("sourceSpatialReference"), metadata.get("spatialReference")]
    extent = metadata.get("extent")
    if isinstance(extent, Mapping):
        references.append(extent.get("spatialReference"))
    for reference in references:
        if reference is None:
            continue
        crs, warnings = canonical_spatial_reference(
            dict(reference) if isinstance(reference, Mapping) else reference
        )
        crs_warnings.extend(warnings)
        if crs:
            candidates.append(crs)
    unique_crs = tuple(sorted(set(candidates)))
    if len(unique_crs) > 1:
        crs_warnings.append("ARCGIS_CRS_CONTRADICTION")
        source_crs = None
    else:
        source_crs = unique_crs[0] if unique_crs else None
    if not references or all(reference is None for reference in references):
        crs_warnings.append("ARCGIS_CRS_MISSING")
    if source_crs:
        crs_warnings = [warning for warning in crs_warnings if warning != "ARCGIS_CRS_MISSING"]
    return ArcGisLayerProfile(
        layer_id=metadata.get("id") if isinstance(metadata.get("id"), int) else None,
        name=str(metadata.get("name")) if metadata.get("name") is not None else None,
        resource_kind=resource_kind,
        geometry_type=str(geometry_type) if geometry_type is not None else None,
        object_id_field=str(oid) if oid else None,
        fields=tuple(fields),
        max_record_count=max_record_count,
        supports_pagination=advanced.get("supportsPagination") is True,
        supports_order_by=advanced.get("supportsOrderBy") is True,
        query_formats=query_formats,
        capabilities=capabilities,
        source_crs=source_crs,
        crs_warning_codes=tuple(dict.fromkeys(crs_warnings)),
        extent=dict(extent) if isinstance(extent, Mapping) else None,
        ogc_endpoints=advertised_ogc_endpoints(service_url, metadata),
    )


__all__ = ["advertised_ogc_endpoints", "layer_profile"]
