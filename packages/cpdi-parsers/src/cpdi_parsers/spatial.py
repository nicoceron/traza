"""GeoJSON/ArcGIS feature parsing and explicit spatial-file handoff."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

import pyarrow as pa

from cpdi_contracts import (
    LocalArtifact,
    ParsedBatch,
    ParseInspection,
    ParserPlan,
    UnsupportedResource,
)
from cpdi_parsers.base import BaseParser

type SpatialFileHandler = Callable[[LocalArtifact, ParserPlan], Iterable[ParsedBatch]]


class GeoJsonArcGisParser(BaseParser):
    parser_id = "geojson-arcgis"
    supported_media_types = frozenset(
        {"application/geo+json", "application/vnd.geo+json", "application/json"}
    )
    supported_extensions = frozenset({".geojson", ".json"})

    def inspect(self, artifact: LocalArtifact) -> ParseInspection:
        with artifact.local_path.open("rb") as stream:
            prefix = stream.read(65536)
        lowered = prefix.lower()
        if b'"featurecollection"' in lowered or (
            b'"features"' in lowered and b'"geometry"' in lowered
        ):
            confidence = 0.97
        elif Path(artifact.filename).suffix.casefold() == ".geojson":
            confidence = 0.7
        else:
            confidence = 0.0
        return ParseInspection(
            parser_id=self.parser_id,
            confidence=confidence,
            detected_media_type="application/geo+json" if confidence else artifact.media_type,
            detected_encoding="utf-8",
        )

    @staticmethod
    def _rows(artifact: LocalArtifact, plan: ParserPlan) -> Iterator[pa.RecordBatch]:
        try:
            with artifact.local_path.open("r", encoding=plan.encoding or "utf-8") as stream:
                payload = json.load(stream)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise UnsupportedResource(
                "Spatial JSON could not be parsed.", code="GEOJSON_INVALID"
            ) from error
        features = payload.get("features") if isinstance(payload, dict) else None
        if not isinstance(features, list):
            raise UnsupportedResource("Spatial JSON has no feature list.", code="FEATURES_MISSING")
        rows: list[dict[str, object]] = []
        for ordinal, feature in enumerate(features):
            if not isinstance(feature, dict):
                continue
            properties = feature.get("properties")
            if not isinstance(properties, dict):
                properties = feature.get("attributes")
            row = dict(properties) if isinstance(properties, dict) else {}
            row["__cpdi_feature_id"] = feature.get("id")
            row["__cpdi_geometry_json"] = json.dumps(
                feature.get("geometry"), sort_keys=True, separators=(",", ":")
            )
            row["__cpdi_feature_ordinal"] = ordinal
            rows.append(row)
            if len(rows) >= plan.batch_rows:
                yield pa.RecordBatch.from_pylist(rows)
                rows.clear()
        if rows:
            yield pa.RecordBatch.from_pylist(rows)

    def parse(self, artifact: LocalArtifact, plan: ParserPlan) -> Iterator[ParsedBatch]:
        self._reset_metrics()
        self.metrics.warning_codes.append("GEOMETRY_REQUIRES_P06_VALIDATION")
        yield from self._emit(artifact, plan, self._rows(artifact, plan))


class SpatialFileParser(BaseParser):
    parser_id = "spatial-file-handoff"
    supported_media_types = frozenset(
        {"application/geopackage+sqlite3", "application/x-esri-shapefile"}
    )
    supported_extensions = frozenset({".gpkg", ".shp"})

    def __init__(self, handler: SpatialFileHandler | None = None) -> None:
        super().__init__()
        self._handler = handler

    def inspect(self, artifact: LocalArtifact) -> ParseInspection:
        extension = Path(artifact.filename).suffix.casefold()
        with artifact.local_path.open("rb") as stream:
            prefix = stream.read(100)
        if extension == ".gpkg" and prefix.startswith(b"SQLite format 3\x00"):
            confidence = 0.95
        elif extension == ".shp" and len(prefix) >= 4 and prefix[:4] == b"\x00\x00\x27\x0a":
            confidence = 0.95
        else:
            confidence = 0.4 if extension in self.supported_extensions else 0.0
        return ParseInspection(
            parser_id=self.parser_id,
            confidence=confidence,
            detected_media_type=artifact.media_type,
            detected_encoding=None,
            warning_codes=["P06_SPATIAL_HANDOFF_REQUIRED"],
        )

    def parse(self, artifact: LocalArtifact, plan: ParserPlan) -> Iterator[ParsedBatch]:
        self._reset_metrics()
        if self._handler is None:
            raise UnsupportedResource(
                "Spatial file requires the configured P06 handoff.",
                code="SPATIAL_HANDOFF_UNAVAILABLE",
            )
        for parsed in self._handler(artifact, plan):
            if parsed.contract.contract_id != plan.table_contract.contract_id:
                raise UnsupportedResource(
                    "Spatial handoff returned the wrong contract.", code="SPATIAL_CONTRACT_MISMATCH"
                )
            self.metrics.rows_seen += parsed.batch.num_rows
            self.metrics.rows_emitted += parsed.batch.num_rows
            yield parsed


__all__ = ["GeoJsonArcGisParser", "SpatialFileHandler", "SpatialFileParser"]
