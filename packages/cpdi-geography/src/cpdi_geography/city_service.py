"""Read-only serving of published city geo layer revisions.

Every read is bound to one published, integrity-verified revision. Selections
are computed over the complete retained layer, so a result never depends on
which tiles a browser happened to load.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    IntegrityFailure,
    NotFound,
    ResourceLimitExceeded,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.geo_briefs import CityBriefSelection, CityBriefSnapshot
from cpdi_contracts.geo_city import (
    GeoCatalog,
    GeoCircle,
    GeoDistribution,
    GeoDistributionItem,
    GeoHexbins,
    GeoLayerManifest,
    GeoLayerSummary,
    GeoSelection,
    GeoUnavailableLayer,
)
from cpdi_contracts.geo_integrity import GeoRevisionIntegrityProof
from cpdi_geography.city_build import CityLayerStore
from cpdi_geography.city_integrity import RetainedArtifactMismatch, file_identity
from cpdi_geography.city_layers import (
    H3_RESOLUTIONS,
    PROFILES,
    CityLayerSpec,
    layer_spec,
    layer_specs,
)
from cpdi_lakehouse import GeoHexbinRequest, GeoLayerRuntime, GeoTallyRequest

_MAX_HEXBIN_SPAN_DEGREES = 1.5


class CityGeoService:
    """Serves published revisions; analytical reads run one at a time per process.

    Each analytical query may use the whole DuckDB budget (768 MiB measured enough
    for 5 km circles over the IDIGER ponding polygons), so a bounded slot keeps
    concurrent requests from stacking budgets inside the API container. A request
    that cannot get the slot in time fails retryably instead of queueing forever.
    """

    def __init__(
        self,
        root: Path,
        *,
        scratch: Path,
        memory_limit_mb: int = 768,
        query_slots: int = 1,
        slot_wait_seconds: float = 20.0,
        integrity_observer=None,
    ) -> None:
        self._store = CityLayerStore(root)
        self._runtime = GeoLayerRuntime(scratch, memory_limit_mb=memory_limit_mb)
        self._verified: dict[tuple[str, ...], tuple[int, ...]] = {}
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(query_slots)
        self._slot_wait_seconds = slot_wait_seconds
        self._integrity_observer = integrity_observer
        self._proof_slot = threading.BoundedSemaphore(1)

    @contextmanager
    def _query_slot(self) -> Iterator[None]:
        if not self._slots.acquire(timeout=self._slot_wait_seconds):
            raise DependencyUnavailable(
                "Geo analytics are busy; retry shortly.", code="GEO_QUERY_BUSY"
            )
        try:
            yield
        finally:
            self._slots.release()

    def _published(self, spec: CityLayerSpec) -> GeoLayerManifest | None:
        manifest = self._store.current(spec.layer_id)
        if manifest is None or manifest.spec_sha256 != spec.spec_sha256:
            # A changed reviewed specification retires the old revision: it no
            # longer describes what this code would build and must be rebuilt.
            return None
        self._verify(manifest)
        return manifest

    @staticmethod
    def _file_stamp(directory: Path) -> tuple[int, ...]:
        return tuple(
            value
            for name in ("manifest.json", "features.parquet", "tiles.mbtiles")
            for value in file_identity(directory / name)
        )

    def _verify(self, manifest: GeoLayerManifest) -> None:
        directory = self._store.revision_dir(manifest.layer_id, manifest.revision_id)
        stamp = self._file_stamp(directory)
        key = (manifest.layer_id, manifest.revision_id, manifest.sha256)
        with self._lock:
            if self._verified.get(key) == stamp:
                return
        try:
            self._store.verify(manifest, directory)
        except RetainedArtifactMismatch as error:
            if self._integrity_observer is not None:
                self._integrity_observer(
                    error.evidence, lambda: self._confirm_stamp(directory, stamp, manifest)
                )
            raise
        if self._file_stamp(directory) != stamp:
            raise IntegrityFailure(
                "Retained geo layer changed during verification.", code="GEO_LAYER_INTEGRITY"
            )
        with self._lock:
            self._verified[key] = stamp
            # Repeated publications must not grow a process-lifetime proof history.
            while len(self._verified) > 64:
                del self._verified[next(iter(self._verified))]

    def _confirm_stamp(self, directory, stamp, manifest):
        if (
            self._file_stamp(directory) != stamp
            or self._store.manifest(manifest.layer_id, manifest.revision_id) != manifest
        ):
            raise IntegrityFailure(
                "Retained observation changed before recording.", code="GEO_LAYER_INTEGRITY"
            )

    def _require(
        self, layer_id: str, revision_id: str | None = None
    ) -> tuple[CityLayerSpec, GeoLayerManifest]:
        spec = layer_spec(layer_id)
        if revision_id is not None:
            if not self._store.revision_dir(layer_id, revision_id).is_dir():
                raise NotFound(
                    "City layer revision is no longer retained.", code="GEO_REVISION_UNAVAILABLE"
                )
            manifest = self._store.manifest(layer_id, revision_id)
            if manifest.spec_sha256 != spec.spec_sha256:
                raise NotFound("City layer revision is retired.", code="GEO_REVISION_RETIRED")
            self._verify(manifest)
            return spec, manifest
        manifest = self._published(spec)
        if manifest is None:
            raise NotFound("City layer is not published.", code="GEO_LAYER_UNPUBLISHED")
        return spec, manifest

    def catalog(self) -> GeoCatalog:
        layers, cities, unavailable = [], {}, []
        for spec in layer_specs():
            # A damaged or retired revision is listed, never silently dropped, and
            # does not take the other layers down with it. Resolve each pointer
            # once so the integrity decision and returned summary bind one manifest.
            code = None
            try:
                manifest = self._store.current(spec.layer_id)
                if manifest is None:
                    continue
                if manifest.spec_sha256 != spec.spec_sha256:
                    code = "GEO_REVISION_RETIRED"
                else:
                    self._verify(manifest)
            except IntegrityFailure as error:
                code = error.to_error_detail().code
            if code:
                cities[spec.city.city_id] = spec.city
                unavailable.append(
                    GeoUnavailableLayer(
                        layer_id=spec.layer_id,
                        city_id=spec.city.city_id,
                        title=spec.title,
                        code=code,
                    )
                )
                continue
            cities[spec.city.city_id] = spec.city
            layers.append(
                GeoLayerSummary(
                    layer_id=manifest.layer_id,
                    revision_id=manifest.revision_id,
                    city_id=spec.city.city_id,
                    theme=manifest.theme,
                    analytics=manifest.analytics,
                    title=manifest.title,
                    description=manifest.description,
                    geometry_kind=manifest.geometry_kind,
                    source=manifest.source,
                    table_join=manifest.table_join,
                    retrieved_to=manifest.acquisition.retrieved_to,
                    row_count=manifest.features.row_count,
                    bounds=manifest.features.bounds,
                    tiles=manifest.tiles,
                    fields=manifest.fields,
                    quality=manifest.quality,
                    method_notes=manifest.method_notes,
                    filters=list(spec.filters()),
                    map_field=spec.map_field,
                    map_breaks=list(spec.map_breaks),
                )
            )
        return GeoCatalog(cities=list(cities.values()), layers=layers, unavailable=unavailable)

    def tile(self, layer_id: str, revision_id: str, z: int, x: int, y: int) -> bytes | None:
        """Gzip-compressed MVT bytes, or ``None`` for an empty tile of a real revision."""

        spec = layer_spec(layer_id)
        manifest = self._store.manifest(layer_id, revision_id)
        if manifest.spec_sha256 != spec.spec_sha256:
            raise NotFound("City layer revision is retired.", code="GEO_REVISION_RETIRED")
        self._verify(manifest)
        if not (manifest.tiles.min_zoom <= z <= manifest.tiles.max_zoom) or not (
            0 <= x < (1 << z) and 0 <= y < (1 << z)
        ):
            return None
        path = self._store.revision_dir(layer_id, revision_id) / "tiles.mbtiles"
        connection = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
        try:
            row = connection.execute(
                "SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
                (z, x, (1 << z) - 1 - y),
            ).fetchone()
        finally:
            connection.close()
        return None if row is None else bytes(row[0])

    def selection(
        self,
        layer_id: str,
        circle: GeoCircle | None,
        filters: Mapping[str, Sequence[str | float]],
        *,
        revision_id: str | None = None,
        related_revisions: Mapping[str, str] | None = None,
        unavailable_related_layers: Mapping[str, str] | None = None,
    ) -> GeoSelection:
        """Read a retained revision, or the current revision when no id is supplied."""

        spec, manifest = self._require(layer_id, revision_id)
        if circle is not None and circle.radius_m > spec.max_radius_m:
            raise ContractViolation("Selection radius too large.", code="GEO_RADIUS_TOO_LARGE")
        if related_revisions is not None:
            allowed = (
                {
                    item.layer_id
                    for item in layer_specs()
                    if item.theme == "hazard" and item.city.city_id == spec.city.city_id
                }
                if spec.analytics == "census_blocks"
                else set()
            )
            if set(related_revisions) - allowed:
                raise ContractViolation(
                    "Unrelated layer revision.", code="GEO_BRIEF_RELATED_INVALID"
                )
        with self._query_slot():
            outcome = PROFILES[spec.analytics].run(
                self._runtime, self._features(manifest), spec, circle, filters
            )
            distributions, related = list(outcome.distributions), {}
            if spec.analytics == "census_blocks":
                for exposure, hazard in self._exposure(
                    spec, manifest, circle, related_revisions, unavailable_related_layers
                ):
                    distributions.append(exposure)
                    if hazard is not None:
                        related[hazard.layer_id] = hazard.revision_id
        return GeoSelection(
            layer_id=layer_id,
            revision_id=manifest.revision_id,
            circle=circle,
            filters={key: list(values) for key, values in filters.items()},
            count=outcome.count,
            totals=outcome.totals,
            distributions=distributions,
            statistics=outcome.statistics,
            feature_ids=None if outcome.ids is None else list(outcome.ids),
            feature_ids_truncated=outcome.ids_truncated,
            method=spec.method_notes[0]
            if circle
            else (
                "Proyección 2026:112 UPZ de la Cabecera Municipal. No incluye población rural."
                if spec.analytics == "population_zones"
                else "Totales de la capa completa publicada."
            ),
            related_revisions=related,
        )

    def refresh_attempts(self, layer_id: str):
        from cpdi_geography.city_refresh import CityRefreshJournal

        return CityRefreshJournal(self._store.root).attempts(layer_id)

    def retained_manifest(self, layer_id: str, revision_id: str | None = None) -> GeoLayerManifest:
        """Return the manifest only after normal spec and retained-file verification."""
        return self._require(layer_id, revision_id)[1]

    def integrity_proof(self, layer_id: str, revision_id: str | None, *, deadline: float):
        """Fresh bounded hashes for restoration; never use a warm proof cache."""
        spec = layer_spec(layer_id)
        if not self._proof_slot.acquire(blocking=False):
            raise DependencyUnavailable("Geo verification busy.", code="GEO_QUERY_BUSY")
        try:
            if time.monotonic() >= deadline:
                raise TimeoutError("GEO_INTEGRITY_PROOF_DEADLINE")
            pointer = self._store.layer_dir(layer_id) / "current.json"
            pointer_stamp = file_identity(pointer) if revision_id is None else None
            manifest = (
                self._store.current(layer_id)
                if revision_id is None
                else self._store.manifest(layer_id, revision_id)
            )
            if manifest is None or manifest.spec_sha256 != spec.spec_sha256:
                raise IntegrityFailure(
                    "Retained specification unavailable.", code="GEO_LAYER_INTEGRITY"
                )
            directory = self._store.revision_dir(layer_id, manifest.revision_id)
            observation_stamp = self._file_stamp(directory)
            stamp = file_identity(directory / "manifest.json")
            # The first parsed manifest and this descriptor must still name the same bytes.
            if self._store.manifest(layer_id, manifest.revision_id) != manifest:
                raise IntegrityFailure("Geo manifest changed.", code="GEO_LAYER_INTEGRITY")
            try:
                files = self._store.verify(manifest, directory, deadline=deadline)
            except RetainedArtifactMismatch as error:
                if self._integrity_observer is not None:
                    self._integrity_observer(
                        error.evidence,
                        lambda: self._confirm_stamp(directory, observation_stamp, manifest),
                    )
                raise
            proof = GeoRevisionIntegrityProof(
                layer_id=layer_id,
                revision_id=manifest.revision_id,
                spec_sha256=manifest.spec_sha256,
                manifest_sha256=manifest.sha256,
                manifest_identity=stamp,
                files=files,
                pointer_identity=pointer_stamp,
            )
            self.confirm_integrity_proof(proof)
            return proof
        finally:
            self._proof_slot.release()

    def confirm_integrity_proof(self, proof: GeoRevisionIntegrityProof):
        """A short final identity fence; callers hold their existing decision writer."""
        spec = layer_spec(proof.layer_id)
        directory = self._store.revision_dir(proof.layer_id, proof.revision_id)
        changed = (
            spec.spec_sha256 != proof.spec_sha256
            or file_identity(directory / "manifest.json") != proof.manifest_identity
        )
        changed = changed or any(
            file_identity(directory / item.artifact) != item.identity for item in proof.files
        )
        if proof.pointer_identity is not None:
            changed = (
                changed
                or file_identity(self._store.layer_dir(proof.layer_id) / "current.json")
                != proof.pointer_identity
            )
        if changed:
            raise IntegrityFailure(
                "Retained proof changed before restoration.", code="GEO_INTEGRITY_PROOF_CHANGED"
            )

    def retained_snapshot(self, selector: CityBriefSelection) -> CityBriefSnapshot:
        """Capture the explicit layer and related revisions without any source fetch."""
        _, manifest = self._require(selector.layer_id, selector.revision_id)
        result = self.selection(
            selector.layer_id,
            None if selector.circle is None else selector.circle.geo_circle(),
            selector.filters,
            revision_id=selector.revision_id,
            related_revisions=selector.related_revisions,
        )
        related = [
            self._require(layer, revision)[1]
            for layer, revision in sorted(selector.related_revisions.items())
        ]
        # Any retained-byte change during analytics prevents accepting the capture.
        for item in (manifest, *related):
            self._verify(item)
        return CityBriefSnapshot(
            selector=selector,
            manifest_json=canonical_json_dumps(manifest),
            selection_json=canonical_json_dumps(result),
            selection_sha256=canonical_json_hash(result),
            related_manifest_json=[canonical_json_dumps(item) for item in related],
        )

    def _exposure(
        self, spec, manifest, circle, related_revisions=None, unavailable_related_layers=None
    ):
        """Persons in selected census blocks by covering hazard category, per hazard layer.

        Block-to-zone assignments are derived when either layer is published; this
        only tallies them, so it never repeats point-in-polygon work per request.
        """

        for hazard_spec in layer_specs():
            if hazard_spec.theme != "hazard" or hazard_spec.city.city_id != spec.city.city_id:
                continue
            label = f"Personas (2018) por {hazard_spec.title.split(' · ')[0].lower()}"
            if hazard_spec.layer_id in (unavailable_related_layers or {}):
                yield (
                    self._exposure_note(
                        hazard_spec, label, unavailable_related_layers[hazard_spec.layer_id]
                    ),
                    None,
                )
                continue
            if related_revisions is not None:
                if hazard_spec.layer_id not in related_revisions:
                    continue
                # Retained capture never substitutes today's hazard revision.
                _, hazard = self._require(
                    hazard_spec.layer_id, related_revisions[hazard_spec.layer_id]
                )
            else:
                try:
                    hazard = self._published(hazard_spec)
                except IntegrityFailure:
                    yield (
                        self._exposure_note(
                            hazard_spec,
                            label,
                            "No disponible: la capa de amenaza no superó la verificación "
                            "de integridad de sus archivos retenidos.",
                        ),
                        None,
                    )
                    continue
            if hazard is None:
                continue
            try:
                derivation = self._store.exposure(manifest, hazard)
                if derivation is None:
                    yield (
                        self._exposure_note(
                            hazard_spec,
                            label,
                            "Pendiente: la asignación de manzanas a estas revisiones se calcula al "
                            "publicar las capas y aún no está disponible.",
                        ),
                        hazard,
                    )
                    continue
                result = self._runtime.tally(
                    self._features(manifest),
                    self._store.exposure_path(derivation.anchors, derivation.zones),
                    GeoTallyRequest(
                        precedence=tuple(derivation.precedence),
                        sums=("persons",),
                        circle=None
                        if circle is None
                        else (circle.lon, circle.lat, circle.radius_m),
                    ),
                )
            except ResourceLimitExceeded:
                # One hazard layer exceeding its budget must not fail the census read.
                yield (
                    self._exposure_note(
                        hazard_spec,
                        label,
                        "No disponible: el cálculo superó el límite de recursos. "
                        "Reduce el radio o reintenta.",
                    ),
                    hazard,
                )
                continue
            except IntegrityFailure:
                yield (
                    self._exposure_note(
                        hazard_spec,
                        label,
                        "No disponible: la asignación de manzanas no superó la verificación de "
                        "integridad y debe derivarse de nuevo.",
                    ),
                    hazard,
                )
                continue
            labels = hazard_spec.field(hazard_spec.zone_category).categories or {}
            items = [
                GeoDistributionItem(
                    key=key or "outside",
                    label=labels.get(key, key) if key else "Fuera de zonas de amenaza",
                    value=sums["persons"] or 0.0,
                )
                for key, _, sums in result.rows
            ]
            yield (
                GeoDistribution(
                    name=f"exposure_{hazard_spec.layer_id}",
                    label=label,
                    kind="category",
                    unit="personas",
                    items=items,
                    note=(
                        f"Revisión de amenaza {hazard.revision_id}; asignación por punto interior."
                    ),
                ),
                hazard,
            )

    @staticmethod
    def _exposure_note(hazard_spec: CityLayerSpec, label: str, note: str) -> GeoDistribution:
        return GeoDistribution(
            name=f"exposure_{hazard_spec.layer_id}",
            label=label,
            kind="category",
            unit="personas",
            items=[],
            note=note,
        )

    def hexbins(
        self,
        layer_id: str,
        *,
        resolution: int,
        bbox: tuple[float, float, float, float],
        circle: GeoCircle | None,
        filters: Mapping[str, Sequence[str | float]],
        revision_id: str | None = None,
    ) -> GeoHexbins:
        spec, manifest = self._require(layer_id, revision_id)
        if spec.geometry_kind != "point":
            raise ContractViolation("Layer has no event cells.", code="GEO_HEXBIN_UNSUPPORTED")
        if resolution not in H3_RESOLUTIONS:
            raise ContractViolation("H3 resolution unsupported.", code="GEO_RESOLUTION_INVALID")
        if (
            bbox[2] - bbox[0] > _MAX_HEXBIN_SPAN_DEGREES
            or bbox[3] - bbox[1] > _MAX_HEXBIN_SPAN_DEGREES
        ):
            raise ContractViolation("Hexbin area too large.", code="GEO_BBOX_TOO_LARGE")
        if circle is not None and circle.radius_m > spec.max_radius_m:
            raise ContractViolation("Selection radius too large.", code="GEO_RADIUS_TOO_LARGE")
        request = GeoHexbinRequest(
            cell_column=f"h3_r{resolution}",
            bbox=bbox,
            filters=PROFILES[spec.analytics].closed_filters(spec, filters),
            circle=None if circle is None else (circle.lon, circle.lat, circle.radius_m),
        )
        with self._query_slot():
            result = self._runtime.hexbins(self._features(manifest), request)
        return GeoHexbins(
            layer_id=layer_id,
            revision_id=manifest.revision_id,
            resolution=resolution,
            bbox=bbox,
            circle=circle,
            filters={key: list(values) for key, values in filters.items()},
            cells=list(result.cells),
            total=result.total,
            maximum=max((count for _, count in result.cells), default=0),
            truncated=result.truncated,
        )

    def _features(self, manifest: GeoLayerManifest) -> Path:
        return (
            self._store.revision_dir(manifest.layer_id, manifest.revision_id) / "features.parquet"
        )
