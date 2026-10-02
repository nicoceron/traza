"""Stage, build and publish complete retained revisions of city geo layers.

Acquisition (network) is the caller's job. This module receives source pages,
validates every value against the reviewed specification, builds the retained
GeoParquet and vector tiles through P06, and publishes a revision atomically.
A revision is published only when every source row is accounted for; the
previous revision stays on disk until the next successful publication.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import shutil
import sqlite3
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import h3
import pyarrow as pa
import pyarrow.parquet as pq

from cpdi_contracts import ContractViolation, IntegrityFailure
from cpdi_contracts.geo_city import (
    GeoAcquisition,
    GeoExposureDerivation,
    GeoFeatureFile,
    GeoLayerManifest,
    GeoLayerQuality,
    GeoPopulationJoin,
    GeoRevisionRef,
    GeoTileDescriptor,
)
from cpdi_contracts.geo_integrity import GeoArtifactEvidence, GeoArtifactProof
from cpdi_geography.city_durability import (
    install_bytes,
    read_record_bytes,
    safe_directory,
    sync_directory,
    sync_file,
)
from cpdi_geography.city_integrity import RetainedArtifactMismatch, verified_digest
from cpdi_geography.city_layers import H3_RESOLUTIONS, CityField, CityLayerSpec, layer_specs
from cpdi_lakehouse import GeoAssignmentPlan, GeoLayerBuildPlan, GeoLayerRuntime

MAX_TILE_BYTES = 4_000_000
_ARROW_TYPES = {
    "BIGINT": pa.int64(),
    "INTEGER": pa.int32(),
    "SMALLINT": pa.int16(),
    "DOUBLE": pa.float64(),
    "VARCHAR": pa.string(),
    "DATE": pa.date32(),
}
_BATCH_ROWS = 20_000


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class FeatureStager:
    """Validate source features into a typed staging Parquet file.

    Values the source does not publish (null or a declared sentinel) become
    missing; values outside the reviewed bounds become missing and are counted
    as out of range. Nothing is clamped or imputed.
    """

    def __init__(self, spec: CityLayerSpec, destination: Path) -> None:
        self._spec = spec
        self._destination = destination
        fields = [pa.field("fid", pa.int64(), nullable=False)]
        fields += [pa.field(item.name, _ARROW_TYPES[item.sql_type]) for item in spec.fields]
        if spec.geometry_kind == "point":
            fields += [pa.field(f"h3_r{r}", pa.string()) for r in H3_RESOLUTIONS]
        fields.append(pa.field("geometry_geojson", pa.string()))
        self._schema = pa.schema(fields)
        self._columns: dict[str, list[Any]] = {name: [] for name in self._schema.names}
        self._writer: pq.ParquetWriter | None = None
        self._seen: set[int] = set()
        self.rows = 0
        self.out_of_range = {item.name: 0 for item in spec.fields}
        self.missing = {item.name: 0 for item in spec.fields}

    def __enter__(self) -> FeatureStager:
        self._destination.parent.mkdir(parents=True, exist_ok=True)
        self._writer = pq.ParquetWriter(self._destination, self._schema, compression="zstd")
        return self

    def __exit__(self, *exc: object) -> None:
        if self._writer is not None:
            if exc[0] is None:
                self._flush()
            self._writer.close()
            self._writer = None
        if exc[0] is not None:
            self._destination.unlink(missing_ok=True)

    def add(self, features: Iterable[Mapping[str, Any]]) -> int:
        added = 0
        for feature in features:
            properties = feature.get("properties") or {}
            fid = feature.get("id", properties.get("OBJECTID"))
            if isinstance(fid, bool) or not isinstance(fid, int) or fid in self._seen:
                raise IntegrityFailure(
                    "Source feature identifier missing or repeated.", code="GEO_SOURCE_ID_INVALID"
                )
            self._seen.add(fid)
            self._columns["fid"].append(fid)
            for item in self._spec.fields:
                if item.source not in properties:
                    raise IntegrityFailure(
                        "Source schema lacks a reviewed field.", code="GEO_SOURCE_SCHEMA_CHANGED"
                    )
                self._columns[item.name].append(self._value(item, properties[item.source]))
            geometry = feature.get("geometry")
            if self._spec.geometry_kind == "point":
                cells = _h3_cells(geometry)
                for r in H3_RESOLUTIONS:
                    self._columns[f"h3_r{r}"].append(cells.get(r))
            self._columns["geometry_geojson"].append(
                None if geometry is None else json.dumps(geometry, separators=(",", ":"))
            )
            added += 1
            self.rows += 1
            if len(self._columns["fid"]) >= _BATCH_ROWS:
                self._flush()
        return added

    def _flush(self) -> None:
        if not self._columns["fid"] or self._writer is None:
            return
        self._writer.write_table(pa.table(self._columns, schema=self._schema))
        for values in self._columns.values():
            values.clear()

    def _value(self, item: CityField, raw: Any) -> Any:
        if raw is None or (isinstance(raw, str) and not raw.strip()) or raw in item.missing_values:
            self.missing[item.name] += 1
            return None
        value = _coerce(item, _derive(item.transform, raw) if item.transform else raw)
        if value is None:
            self.out_of_range[item.name] += 1
        return value


def _coerce(item: CityField, raw: Any) -> Any:
    if item.sql_type == "VARCHAR":
        text = str(raw).strip()
        if item.categories is not None and text not in item.categories:
            return None
        if item.transform == "year_month_of_date" and text == "invalid":
            return None
        return text[:120]
    if item.sql_type == "DATE":
        if isinstance(raw, bool) or not isinstance(raw, int | float):
            return None
        day = _source_date(raw)
        return day if day and 1990 <= day.year <= datetime.now(UTC).year + 1 else None
    if isinstance(raw, bool):
        return None
    try:
        number = float(str(raw).replace(",", ".")) if isinstance(raw, str) else float(raw)
    except ValueError:
        return None
    if not math.isfinite(number):
        return None
    if item.minimum is not None and number < item.minimum:
        return None
    if item.maximum is not None and number > item.maximum:
        return None
    if item.sql_type in ("INTEGER", "SMALLINT", "BIGINT"):
        if not number.is_integer():
            return None
        number = int(number)
        if item.categories is not None and str(number) not in item.categories:
            return None
    return number


def _source_date(raw: Any) -> date | None:
    """ArcGIS date fields are epoch milliseconds at UTC midnight of the calendar day."""

    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return None
    try:
        return datetime.fromtimestamp(raw / 1000, tz=UTC).date()
    except (OverflowError, OSError, ValueError):
        return None


def _derive(transform: str, raw: Any) -> Any:
    """Reviewed derivations; an unparseable input yields an out-of-range sentinel."""

    if transform == "hour_of_text":
        text = str(raw).strip()
        head = text.split(":", 1)[0]
        return int(head) if ":" in text and head.isdigit() and len(head) <= 2 else -1
    day = _source_date(raw)
    if day is None:
        return "invalid"
    if transform == "weekday_of_date":
        return day.isoweekday()
    return f"{day.year:04d}-{day.month:02d}"


def _h3_cells(geometry: Any) -> dict[int, str]:
    try:
        lon, lat = geometry["coordinates"][:2]
        if geometry["type"] != "Point" or not (-180 <= lon <= 180 and -90 <= lat <= 90):
            return {}
        return {r: h3.latlng_to_cell(lat, lon, r) for r in H3_RESOLUTIONS}
    except (KeyError, TypeError, ValueError):
        return {}


class MBTilesWriter:
    """Minimal MBTiles 1.3 writer: gzip-compressed PBF tiles in TMS rows."""

    def __init__(self, path: Path, spec: CityLayerSpec, bounds) -> None:
        self._path = path
        path.unlink(missing_ok=True)
        self._db = sqlite3.connect(path)
        self._db.executescript(
            "CREATE TABLE metadata (name TEXT PRIMARY KEY, value TEXT NOT NULL);"
            "CREATE TABLE tiles (zoom_level INTEGER NOT NULL, tile_column INTEGER NOT NULL, "
            "tile_row INTEGER NOT NULL, tile_data BLOB NOT NULL, "
            "PRIMARY KEY (zoom_level, tile_column, tile_row)) WITHOUT ROWID;"
        )
        west, south, east, north = bounds
        fields = {
            name: "String" if spec.field(name).sql_type == "VARCHAR" else "Number"
            for name in spec.tile_properties()
        }
        metadata = {
            "name": spec.layer_id,
            "format": "pbf",
            "type": "overlay",
            "version": "1",
            "minzoom": str(min(spec.tile_zooms)),
            "maxzoom": str(max(spec.tile_zooms)),
            "bounds": f"{west},{south},{east},{north}",
            "json": json.dumps(
                {
                    "vector_layers": [
                        {
                            "id": spec.tile_layer_name,
                            "fields": {"fid": "Number", **fields},
                            "minzoom": min(spec.tile_zooms),
                            "maxzoom": max(spec.tile_zooms),
                        }
                    ]
                },
                sort_keys=True,
            ),
        }
        self._db.executemany("INSERT INTO metadata VALUES (?, ?)", sorted(metadata.items()))
        self.count = 0
        self.features = 0
        self.max_bytes = 0

    def add(self, zoom: int, x: int, y: int, data: bytes, features: int) -> None:
        if len(data) > MAX_TILE_BYTES:
            raise ContractViolation(
                "A vector tile exceeds the reviewed size bound.", code="GEO_TILE_TOO_LARGE"
            )
        packed = gzip.compress(data, compresslevel=6, mtime=0)
        self._db.execute(
            "INSERT INTO tiles VALUES (?, ?, ?, ?)", (zoom, x, (1 << zoom) - 1 - y, packed)
        )
        self.count += 1
        self.features += features
        self.max_bytes = max(self.max_bytes, len(data))

    def close(self) -> None:
        """Commit, then compact into a sibling file and replace the original.

        A plain VACUUM stages a full copy in the system temporary directory; in the
        refresh Job that is a 64 MiB ephemeral volume, smaller than a city's tiles.
        VACUUM INTO keeps the copy on the same volume as the layer being built.
        """
        self._db.commit()
        compacted = self._path.with_name(self._path.name + ".compact")
        compacted.unlink(missing_ok=True)
        self._db.execute("VACUUM INTO ?", (str(compacted),))
        self._db.close()
        os.replace(compacted, self._path)


def build_revision(
    spec: CityLayerSpec,
    *,
    staging: Path,
    stager: FeatureStager,
    acquisition: GeoAcquisition,
    work: Path,
    scratch: Path,
    now: datetime,
    memory_limit_mb: int = 1_536,
    table_join: GeoPopulationJoin | None = None,
) -> tuple[GeoLayerManifest, Path]:
    """Build a complete revision directory under ``work``; return its manifest.

    DuckDB spills to ``scratch`` within ``memory_limit_mb``; the caller removes it.
    """

    if stager.rows != acquisition.count_after:
        raise IntegrityFailure(
            "Staged rows differ from the reconciled source count.", code="GEO_ROWS_UNRECONCILED"
        )
    work.mkdir(parents=True, exist_ok=True)
    runtime = GeoLayerRuntime(scratch, memory_limit_mb=memory_limit_mb, threads=2)
    features_path = work / "features.parquet"
    built = runtime.build(
        GeoLayerBuildPlan(
            staging=staging,
            destination=features_path,
            geometry_kind=spec.geometry_kind,
            bounds=spec.city.bounds,
            columns=spec.columns(),
        )
    )
    if built.staged_count != stager.rows:
        raise IntegrityFailure("Staging file changed.", code="GEO_STAGING_CHANGED")
    if spec.table_projection:
        projection = spec.table_projection
        if (
            table_join is None
            or table_join.table_url != projection.file_url
            or table_join.table_sha256 != projection.file_sha256
            or table_join.table_bytes != projection.file_bytes
            or table_join.boundary_source != spec.source.descriptor()
            or table_join.boundary_acquisition != acquisition
            or built.row_count != projection.selected_rows
            or any(stager.missing.values())
            or any(stager.out_of_range.values())
        ):
            raise IntegrityFailure(
                "Population join changed or lost rows.", code="GEO_POPULATION_JOIN_INVALID"
            )
    elif table_join is not None:
        raise IntegrityFailure("Unexpected population join.", code="GEO_POPULATION_JOIN_INVALID")
    tiles_path = work / "tiles.mbtiles"
    writer = MBTilesWriter(tiles_path, spec, built.bounds or spec.city.bounds)
    try:
        for zoom in spec.tile_zooms:
            for x, y, data, count in runtime.tiles(
                features_path,
                zoom=zoom,
                layer_name=spec.tile_layer_name,
                properties=spec.tile_properties(),
            ):
                writer.add(zoom, x, y, data, count)
    finally:
        writer.close()
    quality = GeoLayerQuality(
        source_rows=stager.rows,
        retained=built.row_count,
        unparseable_geometry=built.unparseable_geometry,
        wrong_geometry_type=built.wrong_geometry_type,
        collapsed_geometry=built.collapsed_geometry,
        outside_city_bounds=built.outside_bounds,
        repaired_geometry=built.repaired_geometry,
        values_out_of_range={k: v for k, v in stager.out_of_range.items() if v},
        values_missing={k: v for k, v in stager.missing.items() if v},
    )
    body: dict[str, Any] = {
        "schema_version": "city-geo-layer/1",
        "layer_id": spec.layer_id,
        "revision_id": f"{now.astimezone(UTC):%Y%m%dT%H%M%SZ}-{built.sha256[:12]}",
        "spec_sha256": spec.spec_sha256,
        "city": spec.city.model_dump(mode="json"),
        "theme": spec.theme,
        "analytics": spec.analytics,
        "title": spec.title,
        "description": spec.description,
        "geometry_kind": spec.geometry_kind,
        "source": spec.source_descriptor().model_dump(mode="json"),
        "fields": [item.descriptor().model_dump(mode="json") for item in spec.fields],
        "acquisition": acquisition.model_dump(mode="json"),
        "features": GeoFeatureFile(
            row_count=built.row_count, bounds=built.bounds, bytes=built.bytes, sha256=built.sha256
        ).model_dump(mode="json"),
        "tiles": GeoTileDescriptor(
            layer_name=spec.tile_layer_name,
            min_zoom=min(spec.tile_zooms),
            max_zoom=max(spec.tile_zooms),
            properties=list(spec.tile_properties()),
            tile_count=writer.count,
            feature_instances=writer.features,
            max_tile_bytes=writer.max_bytes,
            bytes=tiles_path.stat().st_size,
            sha256=_sha256(tiles_path),
        ).model_dump(mode="json"),
        "quality": quality.model_dump(mode="json"),
        "method_notes": list(spec.method_notes),
        "built_at": now.astimezone(UTC),
    }
    if table_join is not None:
        body["table_join"] = table_join.model_dump(mode="json")
    manifest = GeoLayerManifest.sign(body)
    (work / "manifest.json").write_text(
        json.dumps(manifest.model_dump(mode="json"), sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest, work


class CityLayerStore:
    """Filesystem layout: ``<root>/<layer>/revisions/<revision>/`` + ``current.json``."""

    RETAINED_REVISIONS = 2

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def layer_dir(self, layer_id: str) -> Path:
        return self.root / layer_id

    def revision_dir(self, layer_id: str, revision_id: str) -> Path:
        return self.layer_dir(layer_id) / "revisions" / revision_id

    def publish(self, manifest: GeoLayerManifest, built: Path, *, on_published=None) -> Path:
        target = self.revision_dir(manifest.layer_id, manifest.revision_id)
        if target.exists():
            raise ContractViolation("Revision already published.", code="GEO_REVISION_EXISTS")
        retained = GeoLayerManifest.model_validate_json(
            read_record_bytes(built / "manifest.json", 131072)
        )
        if retained != manifest:
            raise IntegrityFailure("Built manifest differs.", code="GEO_MANIFEST_INVALID")
        self.verify(manifest, built)
        safe_directory(target.parent, create=True)
        for name in ("features.parquet", "tiles.mbtiles", "manifest.json"):
            sync_file(built / name)
        sync_directory(built)
        os.replace(built, target)
        sync_directory(target.parent)
        pointer = self.layer_dir(manifest.layer_id) / "current.json"
        install_bytes(
            pointer,
            (
                json.dumps(
                    {"revision_id": manifest.revision_id, "manifest_sha256": manifest.sha256},
                    sort_keys=True,
                )
                + "\n"
            ).encode(),
            replace=True,
        )
        # The accepted pointer is durable before outcome recording and pruning.
        # A failed outcome write leaves the prior files for explicit reconciliation.
        if on_published is not None:
            on_published()
        self._prune(manifest.layer_id, keep=manifest.revision_id)
        self._prune_exposure()
        return target

    def _prune(self, layer_id: str, *, keep: str) -> None:
        revisions = sorted(
            (path for path in (self.layer_dir(layer_id) / "revisions").iterdir() if path.is_dir()),
            key=lambda path: path.name,
        )
        retained = {keep, *(path.name for path in revisions[-self.RETAINED_REVISIONS :])}
        for path in revisions:
            if path.name not in retained:
                shutil.rmtree(path)

    def features_path(self, manifest: GeoLayerManifest) -> Path:
        return self.revision_dir(manifest.layer_id, manifest.revision_id) / "features.parquet"

    def exposure_path(self, anchors: GeoRevisionRef, zones: GeoRevisionRef) -> Path:
        return (
            self.root
            / ".derived"
            / "exposure"
            / f"{anchors.layer_id}@{anchors.revision_id}"
            / f"{zones.layer_id}@{zones.revision_id}.parquet"
        )

    def exposure(
        self, anchors: GeoLayerManifest, zones: GeoLayerManifest
    ) -> GeoExposureDerivation | None:
        """The verified derivation for exactly these two revisions, if one was made."""

        references = (revision_ref(anchors), revision_ref(zones))
        path = self.exposure_path(*references)
        receipt = path.with_suffix(".json")
        if not receipt.is_file():
            return None
        try:
            derivation = GeoExposureDerivation.model_validate_json(
                receipt.read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            raise IntegrityFailure(
                "Exposure derivation receipt is invalid.", code="GEO_EXPOSURE_INTEGRITY"
            ) from None
        if (
            (derivation.anchors, derivation.zones) != references
            or not path.is_file()
            or path.stat().st_size != derivation.bytes
            or _sha256(path) != derivation.sha256
        ):
            raise IntegrityFailure(
                "Exposure derivation differs from its receipt.", code="GEO_EXPOSURE_INTEGRITY"
            )
        return derivation

    def publish_exposure(self, derivation: GeoExposureDerivation, built: Path) -> Path:
        if built.stat().st_size != derivation.bytes or _sha256(built) != derivation.sha256:
            raise IntegrityFailure(
                "Exposure derivation differs from its receipt.", code="GEO_EXPOSURE_INTEGRITY"
            )
        path = self.exposure_path(derivation.anchors, derivation.zones)
        path.parent.mkdir(parents=True, exist_ok=True)
        os.replace(built, path)
        # The receipt lands last: an assignment without one is never served.
        staging = path.with_suffix(".json.tmp")
        staging.write_text(
            json.dumps(derivation.model_dump(mode="json"), sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(staging, path.with_suffix(".json"))
        self._prune_exposure()
        return path

    def _prune_exposure(self) -> None:
        """Drop derivations whose census or hazard revision is no longer retained."""

        base = self.root / ".derived" / "exposure"
        if not base.is_dir():
            return
        for anchors in base.iterdir():
            layer_id, _, revision_id = anchors.name.partition("@")
            if not self.revision_dir(layer_id, revision_id).is_dir():
                shutil.rmtree(anchors)
                continue
            for item in anchors.iterdir():
                layer_id, _, revision_id = item.name.split(".", 1)[0].partition("@")
                if not self.revision_dir(layer_id, revision_id).is_dir():
                    item.unlink()

    def current(self, layer_id: str) -> GeoLayerManifest | None:
        pointer = self.layer_dir(layer_id) / "current.json"
        if not pointer.is_file():
            return None
        try:
            reference = json.loads(pointer.read_text(encoding="utf-8"))
            manifest = self.manifest(layer_id, reference["revision_id"])
        except (KeyError, TypeError, ValueError, OSError):
            raise IntegrityFailure(
                "Published geo layer pointer is invalid.", code="GEO_POINTER_INVALID"
            ) from None
        if manifest.sha256 != reference.get("manifest_sha256"):
            raise IntegrityFailure("Published geo layer changed.", code="GEO_POINTER_INVALID")
        return manifest

    def manifest(self, layer_id: str, revision_id: str) -> GeoLayerManifest:
        path = self.revision_dir(layer_id, revision_id) / "manifest.json"
        try:
            manifest = GeoLayerManifest.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise IntegrityFailure(
                "Geo layer manifest is invalid.", code="GEO_MANIFEST_INVALID"
            ) from None
        if manifest.layer_id != layer_id or manifest.revision_id != revision_id:
            raise IntegrityFailure("Geo manifest binding differs.", code="GEO_MANIFEST_INVALID")
        return manifest

    @staticmethod
    def verify(manifest: GeoLayerManifest, directory: Path, *, deadline=None):
        proofs = []
        for name, expected in (
            ("features.parquet", manifest.features),
            ("tiles.mbtiles", manifest.tiles),
        ):
            path = directory / name
            digest, identity = verified_digest(path, expected.bytes, deadline)
            if digest != expected.sha256:
                raise RetainedArtifactMismatch(
                    GeoArtifactEvidence(
                        layer_id=manifest.layer_id,
                        revision_id=manifest.revision_id,
                        spec_sha256=manifest.spec_sha256,
                        manifest_sha256=manifest.sha256,
                        artifact=name,
                        expected_sha256=expected.sha256,
                        observed_sha256=digest,
                        bytes=expected.bytes,
                    )
                )
            proofs.append(
                GeoArtifactProof(
                    artifact=name, sha256=digest, bytes=expected.bytes, identity=identity
                )
            )
        return proofs


def revision_ref(manifest: GeoLayerManifest) -> GeoRevisionRef:
    return GeoRevisionRef(
        layer_id=manifest.layer_id,
        revision_id=manifest.revision_id,
        manifest_sha256=manifest.sha256,
    )


def exposure_pairs(spec: CityLayerSpec) -> list[tuple[CityLayerSpec, CityLayerSpec]]:
    """Census/hazard layer pairs of the same city whose assignment depends on ``spec``."""

    city = [item for item in layer_specs() if item.city.city_id == spec.city.city_id]
    census = [item for item in city if item.analytics == "census_blocks"]
    hazards = [item for item in city if item.theme == "hazard"]
    if spec in census:
        return [(spec, hazard) for hazard in hazards]
    if spec in hazards:
        return [(anchors, spec) for anchors in census]
    return []


def derive_exposure(
    store: CityLayerStore,
    anchors_spec: CityLayerSpec,
    zones_spec: CityLayerSpec,
    *,
    scratch: Path,
    now: datetime,
    memory_limit_mb: int = 1_536,
) -> GeoExposureDerivation | None:
    """Assign the current census revision's blocks to the current hazard revision's zones.

    Returns the existing derivation when the pair is already derived, and ``None``
    when either side has no current revision built from its reviewed specification.
    """

    anchors, zones = store.current(anchors_spec.layer_id), store.current(zones_spec.layer_id)
    if (
        anchors is None
        or zones is None
        or anchors.spec_sha256 != anchors_spec.spec_sha256
        or zones.spec_sha256 != zones_spec.spec_sha256
    ):
        return None
    if (existing := store.exposure(anchors, zones)) is not None:
        return existing
    for manifest in (anchors, zones):
        store.verify(manifest, store.revision_dir(manifest.layer_id, manifest.revision_id))
    if zones_spec.zone_category is None or not zones_spec.hazard_precedence:
        raise ContractViolation("Zone layer has no precedence.", code="GEO_OVERLAY_INVALID")
    scratch.mkdir(parents=True, exist_ok=True)
    built = scratch / f"{anchors.revision_id}-{zones.revision_id}.parquet"
    result = GeoLayerRuntime(scratch / "duckdb", memory_limit_mb=memory_limit_mb, threads=2).assign(
        GeoAssignmentPlan(
            anchors=store.features_path(anchors),
            zones=store.features_path(zones),
            category=zones_spec.zone_category,
            precedence=zones_spec.hazard_precedence,
            destination=built,
        )
    )
    derivation = GeoExposureDerivation(
        schema_version="city-geo-exposure/1",
        anchors=revision_ref(anchors),
        zones=revision_ref(zones),
        category=zones_spec.zone_category,
        precedence=list(zones_spec.hazard_precedence),
        anchor_count=result.anchors,
        assigned=result.assigned,
        sha256=result.sha256,
        bytes=result.bytes,
        built_at=now,
    )
    store.publish_exposure(derivation, built)
    return derivation
