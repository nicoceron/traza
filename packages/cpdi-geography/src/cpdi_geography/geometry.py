"""Geometry validation, GeoParquet publication, and territorial profiles."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    EvidenceRef,
    GeographyProfile,
    GeometryValidationRequest,
    GeometryValidationResult,
    IntegrityFailure,
    NotFound,
    ObjectRef,
    ReadContext,
    RunContext,
    SpatialInspection,
    SpatialTransformPlan,
    canonical_json_hash,
)
from cpdi_contracts.profile_briefs import (
    PROFILE_GEOGRAPHY_VERSION,
    ProfileCatalog,
    ProfileSelection,
    ProfileSnapshot,
)
from cpdi_lakehouse import SpatialRuntime, SpatialTransformResult

from . import profile_capture
from .crosswalk import GeographyCrosswalkService
from .dane_profile import DaneMarketProfileProvider
from .models import ArtifactPublisher, GeometryRevisionRecord, MetricProfileProvider
from .repository import GeographyReferenceService

_ORDINAL_COLUMN = "__cpdi_source_ordinal"


def _safe_stem(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:32]


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class GeometryService:
    """Validate immutable geometry revisions through the P06 spatial runtime."""

    def __init__(
        self,
        references: GeographyReferenceService,
        spatial: SpatialRuntime,
        revisions: Sequence[GeometryRevisionRecord],
        *,
        artifact_directory: Path,
        publisher: ArtifactPublisher,
        metrics: MetricProfileProvider | None = None,
        crosswalks: GeographyCrosswalkService | None = None,
    ) -> None:
        self._references = references
        self._spatial = spatial
        self._revisions = {item.geometry_revision_id: item for item in revisions}
        if len(self._revisions) != len(revisions):
            raise ContractViolation(
                "Geometry revision ID is duplicated.", code="GEOMETRY_REVISION_DUPLICATE"
            )
        self._artifact_directory = Path(artifact_directory).resolve(strict=False)
        self._publisher = publisher
        self._metrics = metrics or (lambda _geography, _as_of: ())
        self.provider_version = str(
            getattr(self._metrics, "provider_version", "geography-reference-only-v1")
        )
        self.provider_artifact_sha256 = getattr(self._metrics, "artifact_sha256", None)
        self.source_revision_ids = tuple(
            sorted(
                {
                    *(str(item) for item in getattr(self._metrics, "source_revision_ids", ())),
                    *(
                        str(
                            self._references.get_version(
                                unit.geography_version_id
                            ).source_revision_id
                        )
                        for unit in self._references.all_units()
                    ),
                }
            )
        )
        self._crosswalks = crosswalks
        self._validation_status: dict[str, str] = {}
        self._locks: Mapping[str, threading.Lock] = {
            revision_id: threading.Lock() for revision_id in self._revisions
        }
        self._validate_revision_records()

    def _validate_revision_records(self) -> None:
        for record in self._revisions.values():
            if record.geometry_column not in record.table.column_names:
                raise ContractViolation(
                    "Geometry revision is missing its geometry column.",
                    code="GEOMETRY_COLUMN_MISSING",
                )
            if record.source_record_id_column not in record.table.column_names:
                raise ContractViolation(
                    "Geometry revision is missing its source record ID column.",
                    code="GEOMETRY_SOURCE_ID_MISSING",
                )
            ids = record.table.column(record.source_record_id_column)
            if ids.null_count:
                raise ContractViolation(
                    "Geometry source record IDs may not be null.",
                    code="GEOMETRY_SOURCE_ID_NULL",
                )
            if pc.count_distinct(ids).as_py() != record.table.num_rows:
                raise ContractViolation(
                    "Geometry source record IDs must be unique within a revision.",
                    code="GEOMETRY_SOURCE_ID_DUPLICATE",
                )
            if record.expected_area_m2 is not None and record.expected_area_m2 < 0:
                raise ContractViolation(
                    "Expected area cannot be negative.", code="GEOMETRY_EXPECTED_AREA_INVALID"
                )
            if not 0 <= record.area_relative_tolerance <= 1:
                raise ContractViolation(
                    "Area tolerance must be between zero and one.",
                    code="GEOMETRY_AREA_TOLERANCE_INVALID",
                )
            if record.geography_version_id is not None:
                self._references.get_version(record.geography_version_id)

    @staticmethod
    def _evidence(
        record: GeometryRevisionRecord,
        label: str,
        *,
        source_revision_id: str | None = None,
    ) -> EvidenceRef:
        seed = {
            "geometry_revision_id": record.geometry_revision_id,
            "label": label,
            "source_revision_id": source_revision_id or record.source_revision_id,
        }
        return EvidenceRef(
            evidence_id=f"geometry-evidence-{canonical_json_hash(seed)[:32]}",
            evidence_type="source_revision",
            object_id=record.geometry_revision_id,
            source_revision_id=source_revision_id or record.source_revision_id,
            label=label,
            access_class="PUBLIC",
        )

    @staticmethod
    def _with_ordinals(table: pa.Table) -> pa.Table:
        if _ORDINAL_COLUMN in table.column_names:
            raise ContractViolation(
                "Source table uses a reserved reconciliation column.",
                code="GEOMETRY_RESERVED_COLUMN",
            )
        return table.append_column(
            _ORDINAL_COLUMN, pa.array(range(table.num_rows), type=pa.int64())
        )

    def _publish(self, path: Path, content_type: str, expected_hash: str) -> ObjectRef:
        reference = self._publisher(path, content_type)
        if reference.sha256.hex_digest != expected_hash:
            raise IntegrityFailure(
                "Published geometry object hash does not match local artifact.",
                code="GEOMETRY_PUBLISH_HASH_MISMATCH",
            )
        if reference.size_bytes != path.stat().st_size:
            raise IntegrityFailure(
                "Published geometry object size does not match local artifact.",
                code="GEOMETRY_PUBLISH_SIZE_MISMATCH",
            )
        return reference

    def _write_rejected(
        self,
        record: GeometryRevisionRecord,
        source: pa.Table,
        transformed: SpatialTransformResult | None,
        stem: str,
    ) -> tuple[Path, int]:
        rejected = source
        if transformed is not None and transformed.rejected_count:
            retained = transformed.table.column(_ORDINAL_COLUMN)
            rejected_mask = pc.invert(
                pc.is_in(source.column(_ORDINAL_COLUMN), value_set=retained.combine_chunks())
            )
            rejected = source.filter(rejected_mask)
        elif transformed is not None and not transformed.rejected_count:
            rejected = source.slice(0, 0)
        path = self._artifact_directory / f"{stem}.rejected.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        metadata = dict(rejected.schema.metadata or {})
        metadata[b"cpdi:quarantine_reason"] = b"INVALID_OR_REJECTED_GEOMETRY"
        metadata[b"cpdi:source_crs"] = (record.source_crs or "UNKNOWN").encode()
        pq.write_table(rejected.replace_schema_metadata(metadata), path, compression="zstd")
        return path, rejected.num_rows

    def validate_revision(
        self,
        request: GeometryValidationRequest,
        context: RunContext,
    ) -> GeometryValidationResult:
        try:
            record = self._revisions[request.geometry_revision_id]
        except KeyError:
            raise NotFound(
                "Geometry revision was not found.", code="GEOMETRY_REVISION_NOT_FOUND"
            ) from None
        with self._locks[record.geometry_revision_id]:
            return self._validate_locked(record, request, context)

    def _validate_locked(
        self,
        record: GeometryRevisionRecord,
        request: GeometryValidationRequest,
        context: RunContext,
    ) -> GeometryValidationResult:
        inspection = self._spatial.inspect(
            record.table, record.geometry_column, request.source_crs or record.source_crs
        )
        evidence = [*record.evidence, self._evidence(record, "SOURCE_GEOMETRY_REVISION")]
        if str(request.source_revision_id) != record.source_revision_id:
            return self._failed(record, inspection, evidence, "SOURCE_REVISION_CONTRADICTION")
        if request.source_crs is None or record.source_crs is None:
            return self._failed(record, inspection, evidence, "SOURCE_CRS_MISSING")
        if request.source_crs.upper() != record.source_crs.upper():
            return self._failed(record, inspection, evidence, "SOURCE_CRS_CONTRADICTION")
        source = self._with_ordinals(record.table)
        transformed = self._spatial.normalize_to_epsg4326(
            source,
            SpatialTransformPlan(
                geometry_column=record.geometry_column,
                source_crs=request.source_crs,
                repair_mode=request.repair_mode,
                retain_source_geometry=True,
            ),
        )
        inspection = transformed.inspection_after
        warnings = list(inspection.warnings)
        if record.expected_area_m2 is None:
            warnings.append("SOURCE_AREA_UNAVAILABLE")
            area_mismatch = False
        else:
            measurement = self._spatial.measure_area_m2(
                transformed.table,
                record.geometry_column,
                "EPSG:4326",
            )
            denominator = max(record.expected_area_m2, 1.0)
            relative_difference = abs(measurement.area_m2 - record.expected_area_m2) / denominator
            area_mismatch = relative_difference > record.area_relative_tolerance
            warnings.append(f"AREA_RELATIVE_DIFFERENCE:{relative_difference:.8f}")
            if area_mismatch:
                warnings.append("AREA_MISMATCH")
        inspection = inspection.model_copy(update={"warnings": sorted(set(warnings))})
        invalid_after = inspection.null_geometry_count + inspection.invalid_geometry_count
        status = "valid"
        if invalid_after or area_mismatch:
            status = "invalid"
        elif transformed.repaired_count or transformed.rejected_count:
            status = "valid_with_repairs"
        normalized_ref = None
        rejected_ref = None
        stem = _safe_stem(record.geometry_revision_id)
        if not context.dry_run and status in {"valid", "valid_with_repairs"}:
            artifact = self._spatial.write_geoparquet(
                transformed,
                self._artifact_directory / f"{stem}.geoparquet",
            )
            normalized_ref = self._publish(
                artifact.local_path,
                "application/vnd.apache.parquet",
                artifact.sha256.hex_digest,
            )
            evidence.append(self._evidence(record, "NORMALIZED_EPSG4326_GEOPARQUET"))
        rejected_count = transformed.rejected_count
        if status == "invalid":
            rejected_count = source.num_rows
        if not context.dry_run and rejected_count:
            rejected_path, written = self._write_rejected(
                record,
                source,
                transformed if status != "invalid" else None,
                stem,
            )
            digest = _file_sha256(rejected_path)
            rejected_ref = self._publish(
                rejected_path,
                "application/vnd.apache.parquet",
                digest,
            )
            if written != rejected_count:
                raise IntegrityFailure(
                    "Geometry quarantine row accounting did not reconcile.",
                    code="GEOMETRY_QUARANTINE_RECONCILIATION_FAILED",
                )
            evidence.append(self._evidence(record, "REJECTED_GEOMETRY_QUARANTINE"))
        self._validation_status[record.geometry_revision_id] = status
        return GeometryValidationResult(
            geometry_revision_id=record.geometry_revision_id,
            status=status,
            inspection=inspection,
            normalized_artifact=normalized_ref,
            rejected_artifact=rejected_ref,
            evidence=evidence,
        )

    def _failed(
        self,
        record: GeometryRevisionRecord,
        inspection: SpatialInspection,
        evidence: list[EvidenceRef],
        reason: str,
    ) -> GeometryValidationResult:
        inspection = inspection.model_copy(
            update={"warnings": sorted({*inspection.warnings, reason})}
        )
        self._validation_status[record.geometry_revision_id] = "failed"
        evidence.append(self._evidence(record, reason))
        return GeometryValidationResult(
            geometry_revision_id=record.geometry_revision_id,
            status="failed",
            inspection=inspection,
            normalized_artifact=None,
            rejected_artifact=None,
            evidence=evidence,
        )

    def build_profile(
        self,
        geography_id: str,
        as_of: date | None,
        context: ReadContext,
    ) -> GeographyProfile:
        del context
        geography = self._references.get_unit_by_id(geography_id, as_of)
        version = self._references.get_version(geography.geography_version_id)
        metrics = list(self._metrics(geography, as_of))
        source_revision_ids = {str(version.source_revision_id)}
        for metric in metrics:
            source_revision_ids.update(
                str(item.source_revision_id)
                for item in metric.evidence
                if item.source_revision_id is not None
            )
        history_count = sum(
            unit.geography_id == geography_id for unit in self._references.all_units()
        )
        caveats = []
        if version.boundary_object is None:
            caveats.append("BOUNDARY_UNAVAILABLE_TABLE_FALLBACK_REQUIRED")
        if version.status != "current":
            caveats.append("HISTORICAL_TERRITORIAL_VERSION")
        if history_count > 1:
            caveats.append("CROSS_PERIOD_COMPARABILITY_REQUIRES_VERSION_AWARE_ANALYSIS")
        if self._crosswalks is not None:
            caveats.extend(self._crosswalks.comparability_caveats(geography_id))
        associated = [
            status
            for revision_id, status in self._validation_status.items()
            if self._revisions[revision_id].geography_version_id == geography.geography_version_id
        ]
        if associated and all(status in {"invalid", "failed"} for status in associated):
            caveats.append("BOUNDARY_GEOMETRY_NOT_APPROVED_TABLE_FALLBACK_REQUIRED")
        return GeographyProfile(
            geography=geography,
            as_of=as_of,
            metrics=metrics,
            source_revision_ids=sorted(source_revision_ids),
            boundary_version=version,
            caveats=sorted(set(caveats)),
        )

    def _profiles(self):
        """Exact capture exists only for the reviewed DANE provider, never a fallback."""

        if not isinstance(self._metrics, DaneMarketProfileProvider):
            raise DependencyUnavailable(
                "Retained DANE profiles are not configured.",
                code="PROFILE_BRIEF_SOURCE_UNAVAILABLE",
            )
        return self._metrics.retained()

    def _profile_geography(self, geography_id: str):
        geography = self._references.get_unit_in_version(PROFILE_GEOGRAPHY_VERSION, geography_id)
        return geography, self._references.get_version(geography.geography_version_id)

    def profile_catalog(
        self, geography_id: str, as_of: date | None, meanings, context: ReadContext
    ) -> ProfileCatalog:
        del context
        retained = self._profiles()
        geography, version = self._profile_geography(geography_id)
        return profile_capture.profile_catalog(retained, geography, version, as_of, meanings)

    def profile_snapshot(
        self, selector: ProfileSelection, groups, meanings, context: ReadContext
    ) -> ProfileSnapshot:
        del context
        retained = self._profiles()
        geography, version = self._profile_geography(selector.geography_id)
        return profile_capture.profile_snapshot(
            retained, geography, version, selector, groups, meanings
        )

    def profile_proof(self, meanings) -> dict:
        """Operator evidence: the exact file, contracts and a current geography version."""

        proof = profile_capture.profile_proof(self._profiles(), meanings)
        version = self._references.get_version(proof["geography_version_id"])
        if version.status != "current":
            raise DependencyUnavailable(
                "The reviewed DANE geography version is not current.",
                code="PROFILE_BRIEF_GEOGRAPHY_INVALID",
            )
        return {**proof, "geography_version_sha256": canonical_json_hash(version)}


__all__ = ["GeometryService"]
