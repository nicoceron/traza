"""Deterministic assembly of the canonical geography backbone.

The reference service is deliberately small and read-oriented.  This module
is the package-owned composition boundary used by ingestion/orchestration to
turn separately retrieved DIVIPOLA, boundary, and DANE population evidence
into stable projections.  It does not fetch, write a database, or repair
source values.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import date
from itertools import pairwise
from typing import Literal

import pyarrow as pa

from cpdi_contracts import (
    ContractViolation,
    EvidenceRef,
    GeographyUnit,
    GeographyVersion,
    canonical_json_hash,
)

from .loader import GeographyReferenceBundle
from .models import CrosswalkEdge, GeographyIdentifier
from .repository import GeographyReferenceService, normalize_geography_text

PopulationSeries = Literal["denominator", "projection"]
BoundaryLevel = Literal["department", "municipality"]


@dataclass(frozen=True)
class BoundarySource:
    """An evidence-linked boundary table awaiting geography reconciliation.

    ``records`` may be a PyArrow table or a sequence of source-shaped rows.
    Codes are validated before any conversion, so an Arrow integer column is
    rejected instead of being padded or guessed.
    """

    geography_version_id: str
    source_revision_id: str
    level: BoundaryLevel
    records: pa.Table | Sequence[Mapping[str, object]]
    evidence: tuple[EvidenceRef, ...] = ()
    code_column: str = "code"
    name_column: str = "name"
    parent_code_column: str = "parent_code"
    source_record_id_column: str = "source_id"
    source_crs: str | None = None
    geometry_column: str | None = None
    boundary_fingerprint_column: str = "boundary_fingerprint"

    def __post_init__(self) -> None:
        if not self.geography_version_id.strip():
            raise ContractViolation(
                "Boundary source requires a geography version ID.",
                code="GEOGRAPHY_BOUNDARY_VERSION_REQUIRED",
            )
        if not self.source_revision_id.strip():
            raise ContractViolation(
                "Boundary source requires a source revision ID.",
                code="GEOGRAPHY_BOUNDARY_SOURCE_REVISION_REQUIRED",
            )
        if self.level not in {"department", "municipality"}:
            raise ContractViolation(
                "Boundary source level must be department or municipality.",
                code="GEOGRAPHY_BOUNDARY_LEVEL_INVALID",
            )
        object.__setattr__(self, "evidence", _coerce_evidence(self.evidence))


@dataclass(frozen=True)
class PopulationObservation:
    """One DANE denominator or projection observation.

    ``reference_date`` is retained as an exact date, including annual dates
    represented by ``YYYY-01-01``.  A source revision is mandatory; evidence
    is copied into the resulting population and profile projections.
    """

    geography_code: str
    geography_level: BoundaryLevel
    reference_date: date
    value: int | float
    series: PopulationSeries
    source_revision_id: str
    geography_version_id: str | None = None
    evidence: tuple[EvidenceRef, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.geography_code, str) or not self.geography_code.strip():
            raise ContractViolation(
                "Population geography code must be literal non-empty text.",
                code="GEOGRAPHY_POPULATION_CODE_INVALID",
            )
        if self.geography_level not in {"department", "municipality"}:
            raise ContractViolation(
                "Population geography level must be department or municipality.",
                code="GEOGRAPHY_POPULATION_LEVEL_INVALID",
            )
        if self.series not in {"denominator", "projection"}:
            raise ContractViolation(
                "Population series must be denominator or projection.",
                code="GEOGRAPHY_POPULATION_SERIES_INVALID",
            )
        if not self.source_revision_id.strip():
            raise ContractViolation(
                "Population observation requires a source revision ID.",
                code="GEOGRAPHY_POPULATION_SOURCE_REVISION_REQUIRED",
            )
        if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
            raise ContractViolation(
                "Population value must be numeric.", code="GEOGRAPHY_POPULATION_VALUE_INVALID"
            )
        if not math.isfinite(float(self.value)) or float(self.value) < 0:
            raise ContractViolation(
                "Population value must be finite and non-negative.",
                code="GEOGRAPHY_POPULATION_VALUE_INVALID",
            )
        object.__setattr__(self, "evidence", _coerce_evidence(self.evidence))

    @classmethod
    def from_record(
        cls,
        record: Mapping[str, object],
        *,
        source_revision_id: str | None = None,
        evidence: Sequence[EvidenceRef] = (),
    ) -> PopulationObservation:
        """Create an observation from common DANE-shaped field names."""

        code = record.get("geography_code", record.get("code"))
        level = record.get("geography_level", record.get("level"))
        raw_date = record.get("reference_date", record.get("date"))
        if raw_date is None and record.get("year") is not None:
            raw_date = f"{record['year']}-01-01"
        value = record.get("population", record.get("value"))
        series = record.get("series", record.get("population_series", "projection"))
        revision = record.get("source_revision_id", source_revision_id)
        version = record.get("geography_version_id")
        raw_evidence = record.get("evidence", evidence)
        parsed_evidence = (
            tuple(
                item if isinstance(item, EvidenceRef) else EvidenceRef.model_validate(item)
                for item in raw_evidence
            )
            if isinstance(raw_evidence, Sequence) and not isinstance(raw_evidence, (str, bytes))
            else tuple(evidence)
        )
        if not isinstance(code, str) or not isinstance(level, str):
            raise ContractViolation(
                "Population record requires text code and level.",
                code="GEOGRAPHY_POPULATION_RECORD_INVALID",
            )
        if not isinstance(raw_date, (date, str)):
            raise ContractViolation(
                "Population record requires reference_date or year.",
                code="GEOGRAPHY_POPULATION_DATE_REQUIRED",
            )
        parsed_date = raw_date if isinstance(raw_date, date) else _parse_date(raw_date)
        if not isinstance(revision, str):
            raise ContractViolation(
                "Population record requires source_revision_id.",
                code="GEOGRAPHY_POPULATION_SOURCE_REVISION_REQUIRED",
            )
        if not isinstance(series, str) or not isinstance(value, (int, float)):
            raise ContractViolation(
                "Population record has invalid series or value.",
                code="GEOGRAPHY_POPULATION_RECORD_INVALID",
            )
        return cls(
            geography_code=code,
            geography_level=level,  # type: ignore[arg-type]
            reference_date=parsed_date,
            value=value,
            series=series,  # type: ignore[arg-type]
            source_revision_id=revision,
            geography_version_id=version if isinstance(version, str) else None,
            evidence=parsed_evidence,
        )


@dataclass(frozen=True)
class GeographyReconciliationIssue:
    """A durable, explicit issue preventing an unsafe reconciliation."""

    issue_type: str
    severity: Literal["error", "warning", "info"]
    message: str
    geography_version_id: str | None = None
    geography_id: str | None = None
    code: str | None = None
    source_revision_ids: tuple[str, ...] = ()
    evidence: tuple[EvidenceRef, ...] = ()
    details: dict[str, object] = field(default_factory=dict)
    issue_id: str = field(init=False)

    def __post_init__(self) -> None:
        payload = {
            "issue_type": self.issue_type,
            "severity": self.severity,
            "message": self.message,
            "geography_version_id": self.geography_version_id,
            "geography_id": self.geography_id,
            "code": self.code,
            "source_revision_ids": sorted(set(self.source_revision_ids)),
            "evidence_ids": sorted(item.evidence_id for item in self.evidence),
            "details": _jsonable(self.details),
        }
        object.__setattr__(self, "details", dict(self.details))
        object.__setattr__(self, "issue_id", f"geo-issue-{canonical_json_hash(payload)[:32]}")


@dataclass(frozen=True)
class CanonicalGeographyBackbone:
    """Immutable in-memory projections consumed by P15 and later writers."""

    reference_service: GeographyReferenceService = field(repr=False, compare=False)
    versions: tuple[GeographyVersion, ...]
    units: tuple[GeographyUnit, ...]
    identifiers: tuple[GeographyIdentifier, ...]
    crosswalks: tuple[CrosswalkEdge, ...]
    boundaries: pa.Table = field(repr=False, compare=False)
    population: pa.Table = field(repr=False, compare=False)
    profile: pa.Table = field(repr=False, compare=False)
    issues: tuple[GeographyReconciliationIssue, ...]
    content_hash: str

    def to_arrow_tables(self) -> dict[str, pa.Table]:
        """Return deterministic package-owned projections for P15/P06."""

        return {
            "geography_unit": _unit_table(self.units, self.versions),
            "geography_version": _version_table(self.units, self.versions),
            "geography_identifier": _identifier_table(self.identifiers),
            "geography_boundary": self.boundaries,
            "geography_population": self.population,
            "geography_profile": self.profile,
            "geography_crosswalk": _crosswalk_table(self.crosswalks),
            "geography_reconciliation_issue": _issue_table(self.issues),
        }


class CanonicalGeographyBackboneBuilder:
    """Assemble official geography evidence without unsafe implicit joins."""

    def build(
        self,
        divipola_versions: Sequence[GeographyReferenceBundle],
        *,
        boundaries: Sequence[BoundarySource] = (),
        population: Sequence[PopulationObservation | Mapping[str, object]] = (),
        crosswalks: Sequence[CrosswalkEdge] = (),
    ) -> CanonicalGeographyBackbone:
        bundles = tuple(divipola_versions)
        if not bundles:
            raise ContractViolation(
                "At least one evidence-linked DIVIPOLA version is required.",
                code="GEOGRAPHY_BACKBONE_VERSION_REQUIRED",
            )
        versions = tuple(bundle.version for bundle in bundles)
        if len({item.geography_version_id for item in versions}) != len(versions):
            raise ContractViolation(
                "DIVIPOLA version IDs must be unique.", code="GEOGRAPHY_VERSION_DUPLICATE"
            )
        units = tuple(
            sorted(
                (unit for bundle in bundles for unit in bundle.units),
                key=lambda item: (
                    item.geography_version_id,
                    item.level,
                    item.code,
                    item.geography_id,
                ),
            )
        )
        identifiers = tuple(
            sorted(
                (identifier for bundle in bundles for identifier in bundle.identifiers),
                key=lambda item: (
                    item.scheme,
                    item.value,
                    item.valid_from or date.min,
                    item.geography_id,
                ),
            )
        )
        references = GeographyReferenceService(
            versions,
            units,
            identifiers=identifiers,
            boundary_fingerprints={
                key: value
                for bundle in bundles
                for key, value in bundle.boundary_fingerprints.items()
            },
        )
        issues: list[GeographyReconciliationIssue] = []
        issues.extend(self._version_issues(bundles))
        boundary_rows, boundary_issues = self._reconcile_boundaries(references, bundles, boundaries)
        issues.extend(boundary_issues)
        observations = tuple(
            item
            if isinstance(item, PopulationObservation)
            else PopulationObservation.from_record(item)
            for item in population
        )
        population_rows, population_issues = self._reconcile_population(references, observations)
        issues.extend(population_issues)
        valid_crosswalks, crosswalk_issues = self._validate_crosswalks(references, crosswalks)
        issues.extend(crosswalk_issues)
        issues.sort(key=lambda item: item.issue_id)
        boundaries_table = _boundary_table(boundary_rows)
        population_table = _population_table(population_rows)
        profile_table = _profile_table(units, versions, population_rows, issues)
        content = {
            "versions": [_model_json(item) for item in versions],
            "units": [_model_json(item) for item in units],
            "identifiers": [_jsonable(item) for item in identifiers],
            "crosswalks": [_jsonable(item) for item in valid_crosswalks],
            "boundaries": boundary_rows,
            "population": population_rows,
            "profile": profile_table.to_pylist(),
            "issues": [_jsonable(item) for item in issues],
        }
        return CanonicalGeographyBackbone(
            reference_service=references,
            versions=tuple(
                sorted(
                    versions,
                    key=lambda item: (
                        item.scheme,
                        item.valid_from or date.min,
                        item.geography_version_id,
                    ),
                )
            ),
            units=units,
            identifiers=identifiers,
            crosswalks=valid_crosswalks,
            boundaries=boundaries_table,
            population=population_table,
            profile=profile_table,
            issues=tuple(issues),
            content_hash=canonical_json_hash(_jsonable(content)),
        )

    @staticmethod
    def _version_issues(
        bundles: Sequence[GeographyReferenceBundle],
    ) -> list[GeographyReconciliationIssue]:
        issues: list[GeographyReconciliationIssue] = []
        by_code: dict[tuple[str, str, str], list[GeographyUnit]] = defaultdict(list)
        for bundle in bundles:
            version = bundle.version
            evidence = _source_evidence(version.source_revision_id, version.geography_version_id)
            if version.boundary_object is None:
                issues.append(
                    GeographyReconciliationIssue(
                        issue_type="BOUNDARY_EVIDENCE_MISSING",
                        severity="warning",
                        message="DIVIPOLA version has no boundary object reference.",
                        geography_version_id=version.geography_version_id,
                        source_revision_ids=(str(version.source_revision_id),),
                        evidence=evidence,
                    )
                )
            for unit in bundle.units:
                by_code[(unit.scheme, unit.level, unit.code)].append(unit)
        for (scheme, level, code), candidates in sorted(by_code.items()):
            stable_ids = sorted({item.geography_id for item in candidates})
            if len(stable_ids) > 1:
                revisions = tuple(
                    sorted(
                        str(bundle.version.source_revision_id)
                        for bundle in bundles
                        if any(unit in candidates for unit in bundle.units)
                    )
                )
                issues.append(
                    GeographyReconciliationIssue(
                        issue_type="CODE_REUSED_REQUIRES_CROSSWALK",
                        severity="warning",
                        message=(
                            "A literal code identifies different stable geographies "
                            "across versions."
                        ),
                        code=code,
                        source_revision_ids=revisions,
                        evidence=tuple(
                            evidence
                            for bundle in bundles
                            for evidence in _source_evidence(
                                str(bundle.version.source_revision_id),
                                bundle.version.geography_version_id,
                            )
                            if any(unit in candidates for unit in bundle.units)
                        ),
                        details={
                            "scheme": scheme,
                            "level": level,
                            "candidate_geography_ids": stable_ids,
                        },
                    )
                )
        ordered_bundles = sorted(
            bundles,
            key=lambda bundle: (
                bundle.version.valid_from or date.min,
                bundle.version.geography_version_id,
            ),
        )
        for left, right in pairwise(ordered_bundles):
            left_units = {unit.geography_id: unit for unit in left.units}
            right_units = {unit.geography_id: unit for unit in right.units}
            left_fingerprints = left.boundary_fingerprints
            right_fingerprints = right.boundary_fingerprints
            for geography_id in sorted(left_units.keys() | right_units.keys()):
                before = left_units.get(geography_id)
                after = right_units.get(geography_id)
                change_types: list[str] = []
                if before is None:
                    change_types.append("added")
                elif after is None:
                    change_types.append("removed")
                else:
                    if before.code != after.code:
                        change_types.append("code")
                    if before.parent_geography_id != after.parent_geography_id:
                        change_types.append("hierarchy")
                    if left_fingerprints.get(
                        (left.version.geography_version_id, geography_id)
                    ) != right_fingerprints.get(
                        (right.version.geography_version_id, geography_id)
                    ) and (
                        left_fingerprints.get((left.version.geography_version_id, geography_id))
                        is not None
                        or right_fingerprints.get(
                            (right.version.geography_version_id, geography_id)
                        )
                        is not None
                    ):
                        change_types.append("geometry")
                if not change_types:
                    continue
                revisions = (
                    str(left.version.source_revision_id),
                    str(right.version.source_revision_id),
                )
                issues.append(
                    GeographyReconciliationIssue(
                        issue_type="BOUNDARY_CHANGE_REQUIRES_CROSSWALK"
                        if {"added", "removed"}.intersection(change_types)
                        else "BOUNDARY_CHANGE_REQUIRES_REVIEW",
                        severity="warning",
                        message=(
                            "Territorial versions differ and must be reconciled explicitly; "
                            "no implicit geography merge was created."
                        ),
                        geography_version_id=right.version.geography_version_id,
                        geography_id=geography_id,
                        code=(after or before).code,
                        source_revision_ids=revisions,
                        evidence=(
                            *_source_evidence(
                                str(left.version.source_revision_id),
                                left.version.geography_version_id,
                            ),
                            *_source_evidence(
                                str(right.version.source_revision_id),
                                right.version.geography_version_id,
                            ),
                        ),
                        details={
                            "from_version_id": left.version.geography_version_id,
                            "to_version_id": right.version.geography_version_id,
                            "change_types": change_types,
                            "from_code": before.code if before else None,
                            "to_code": after.code if after else None,
                        },
                    )
                )
        return issues

    def _reconcile_boundaries(
        self,
        references: GeographyReferenceService,
        bundles: Sequence[GeographyReferenceBundle],
        sources: Sequence[BoundarySource],
    ) -> tuple[list[dict[str, object]], list[GeographyReconciliationIssue]]:
        del bundles
        rows: list[dict[str, object]] = []
        issues: list[GeographyReconciliationIssue] = []
        seen: dict[tuple[str, str], list[int]] = defaultdict(list)
        row_evidence: dict[int, tuple[EvidenceRef, ...]] = {}
        for source in sources:
            try:
                version = references.get_version(source.geography_version_id)
            except ContractViolation:
                issues.append(
                    self._issue(
                        "BOUNDARY_VERSION_UNKNOWN",
                        "error",
                        "Boundary source references an unknown DIVIPOLA version.",
                        version_id=source.geography_version_id,
                        revision=source.source_revision_id,
                        evidence=source.evidence,
                    )
                )
                continue
            if str(version.source_revision_id) != source.source_revision_id:
                issues.append(
                    self._issue(
                        "BOUNDARY_SOURCE_REVISION_CONTRADICTION",
                        "error",
                        "Boundary source revision does not match its DIVIPOLA version.",
                        version_id=source.geography_version_id,
                        revision=source.source_revision_id,
                        evidence=source.evidence,
                    )
                )
                continue
            source_rows = _source_rows(source.records, source.code_column)
            for ordinal, raw in enumerate(source_rows):
                code_value = raw.get(source.code_column)
                code = code_value.strip() if isinstance(code_value, str) else None
                if code is None:
                    issues.append(
                        self._issue(
                            "BOUNDARY_CODE_NOT_TEXT",
                            "error",
                            "Boundary code is not literal text; row was not reconciled.",
                            version_id=source.geography_version_id,
                            revision=source.source_revision_id,
                            evidence=source.evidence,
                            details={"row_ordinal": ordinal},
                        )
                    )
                    continue
                expected_width = 2 if source.level == "department" else 5
                if not code.isdigit() or len(code) != expected_width:
                    issues.append(
                        self._issue(
                            "BOUNDARY_CODE_SHAPE_INVALID",
                            "error",
                            "Boundary code has the wrong width for its geography level.",
                            version_id=source.geography_version_id,
                            code=code,
                            revision=source.source_revision_id,
                            evidence=source.evidence,
                            details={"expected_width": expected_width, "row_ordinal": ordinal},
                        )
                    )
                    continue
                candidates = tuple(
                    unit
                    for unit in references.all_units()
                    if unit.geography_version_id == source.geography_version_id
                    and unit.level == source.level
                    and unit.scheme == version.scheme
                    and unit.code == code
                )
                if len(candidates) != 1:
                    issues.append(
                        self._issue(
                            "BOUNDARY_CODE_UNRESOLVED"
                            if not candidates
                            else "BOUNDARY_CODE_AMBIGUOUS",
                            "error",
                            "Boundary code does not map to exactly one unit in its version.",
                            version_id=source.geography_version_id,
                            code=code,
                            revision=source.source_revision_id,
                            evidence=source.evidence,
                            details={"row_ordinal": ordinal, "candidate_count": len(candidates)},
                        )
                    )
                    continue
                unit = candidates[0]
                seen[(source.geography_version_id, code)].append(len(rows))
                supplied_name = raw.get(source.name_column)
                if isinstance(supplied_name, str) and normalize_geography_text(
                    supplied_name
                ) != normalize_geography_text(unit.name):
                    issues.append(
                        self._issue(
                            "BOUNDARY_NAME_MISMATCH",
                            "warning",
                            "Boundary name differs from the code-resolved DIVIPOLA name; "
                            "code linkage was retained.",
                            version_id=source.geography_version_id,
                            geography_id=unit.geography_id,
                            code=code,
                            revision=source.source_revision_id,
                            evidence=source.evidence,
                            details={"source_name": supplied_name, "canonical_name": unit.name},
                        )
                    )
                parent_code = raw.get(source.parent_code_column)
                if parent_code not in (None, "") and unit.parent_geography_id is not None:
                    parent = references.get_unit_in_version(
                        source.geography_version_id, unit.parent_geography_id
                    )
                    if not isinstance(parent_code, str) or parent_code.strip() != parent.code:
                        issues.append(
                            self._issue(
                                "BOUNDARY_PARENT_MISMATCH",
                                "error",
                                "Boundary parent code contradicts the versioned "
                                "DIVIPOLA hierarchy.",
                                version_id=source.geography_version_id,
                                geography_id=unit.geography_id,
                                code=code,
                                revision=source.source_revision_id,
                                evidence=source.evidence,
                                details={
                                    "source_parent_code": parent_code,
                                    "canonical_parent_code": parent.code,
                                },
                            )
                        )
                        continue
                source_id = raw.get(source.source_record_id_column)
                if source_id in (None, ""):
                    source_id = f"row-{ordinal:012d}"
                    issues.append(
                        self._issue(
                            "BOUNDARY_SOURCE_ID_INFERRED",
                            "info",
                            "Boundary source row has no source feature ID; deterministic "
                            "ordinal was used.",
                            version_id=source.geography_version_id,
                            geography_id=unit.geography_id,
                            code=code,
                            revision=source.source_revision_id,
                            evidence=source.evidence,
                            details={"row_ordinal": ordinal},
                        )
                    )
                fingerprint = raw.get(source.boundary_fingerprint_column)
                if not isinstance(fingerprint, str) and source.geometry_column:
                    geometry = raw.get(source.geometry_column)
                    fingerprint = (
                        f"source-{canonical_json_hash(_jsonable(geometry))[:32]}"
                        if geometry is not None
                        else None
                    )
                rows.append(
                    {
                        "geography_version_id": source.geography_version_id,
                        "geography_id": unit.geography_id,
                        "scheme": unit.scheme,
                        "code": code,
                        "name": unit.name,
                        "level": unit.level,
                        "parent_geography_id": unit.parent_geography_id,
                        "source_record_id": str(source_id),
                        "source_revision_id": source.source_revision_id,
                        "source_crs": source.source_crs,
                        "boundary_fingerprint": fingerprint,
                        "evidence_ids": [
                            item.evidence_id
                            for item in _source_evidence(
                                source.source_revision_id,
                                source.geography_version_id,
                                source.evidence,
                            )
                        ],
                    }
                )
                row_evidence[len(rows) - 1] = _source_evidence(
                    source.source_revision_id,
                    source.geography_version_id,
                    source.evidence,
                )
        duplicate_indexes = {
            index for indexes in seen.values() if len(indexes) > 1 for index in indexes
        }
        if duplicate_indexes:
            duplicate_rows = [(index, rows[index]) for index in sorted(duplicate_indexes)]
            rows = [row for index, row in enumerate(rows) if index not in duplicate_indexes]
            for index, row in duplicate_rows:
                issues.append(
                    self._issue(
                        "DUPLICATE_BOUNDARY_CODE",
                        "error",
                        "Multiple boundary rows map to the same versioned code; none were merged.",
                        version_id=str(row["geography_version_id"]),
                        geography_id=str(row["geography_id"]),
                        code=str(row["code"]),
                        revision=str(row["source_revision_id"]),
                        evidence=row_evidence.get(index, ()),
                        details={"action": "excluded_from_canonical_projection"},
                    )
                )
        rows.sort(
            key=lambda row: (
                str(row["geography_version_id"]),
                str(row["code"]),
                str(row["source_record_id"]),
            )
        )
        return rows, issues

    def _reconcile_population(
        self,
        references: GeographyReferenceService,
        observations: Sequence[PopulationObservation],
    ) -> tuple[list[dict[str, object]], list[GeographyReconciliationIssue]]:
        rows: list[dict[str, object]] = []
        issues: list[GeographyReconciliationIssue] = []
        seen: dict[tuple[str, str, date, str], list[int]] = defaultdict(list)
        seen_observations: dict[tuple[str, str, date, str], list[PopulationObservation]] = (
            defaultdict(list)
        )
        for ordinal, observation in enumerate(observations):
            code = observation.geography_code.strip()
            expected_width = 2 if observation.geography_level == "department" else 5
            if not code.isdigit() or len(code) != expected_width:
                issues.append(
                    self._issue(
                        "POPULATION_CODE_SHAPE_INVALID",
                        "error",
                        "Population code has the wrong width; observation was not reconciled.",
                        version_id=observation.geography_version_id,
                        code=code,
                        revision=observation.source_revision_id,
                        evidence=observation.evidence,
                        details={"row_ordinal": ordinal, "expected_width": expected_width},
                    )
                )
                continue
            candidates = (
                tuple(
                    unit
                    for unit in references.all_units()
                    if unit.scheme == "DIVIPOLA"
                    and unit.level == observation.geography_level
                    and unit.code == code
                    and unit.geography_version_id == observation.geography_version_id
                )
                if observation.geography_version_id
                else references.units_for_code("DIVIPOLA", code, observation.reference_date)
            )
            if len(candidates) != 1:
                issue_type = (
                    "POPULATION_CODE_UNRESOLVED" if not candidates else "POPULATION_CODE_AMBIGUOUS"
                )
                issues.append(
                    self._issue(
                        issue_type,
                        "error",
                        "Population observation does not map to exactly one effective geography.",
                        version_id=observation.geography_version_id,
                        code=code,
                        revision=observation.source_revision_id,
                        evidence=observation.evidence,
                        details={"row_ordinal": ordinal, "candidate_count": len(candidates)},
                    )
                )
                continue
            unit = candidates[0]
            key = (
                unit.geography_version_id,
                unit.geography_id,
                observation.reference_date,
                observation.series,
            )
            seen[key].append(len(rows))
            seen_observations[key].append(observation)
            rows.append(
                {
                    "geography_version_id": unit.geography_version_id,
                    "geography_id": unit.geography_id,
                    "scheme": unit.scheme,
                    "code": unit.code,
                    "level": unit.level,
                    "reference_date": observation.reference_date,
                    "population_value": float(observation.value),
                    "population_series": observation.series,
                    "source_revision_id": observation.source_revision_id,
                    "evidence_ids": [
                        item.evidence_id
                        for item in _source_evidence(
                            observation.source_revision_id, unit.geography_id, observation.evidence
                        )
                    ],
                }
            )
        duplicate_indexes = {
            index for indexes in seen.values() if len(indexes) > 1 for index in indexes
        }
        if duplicate_indexes:
            rows = [row for index, row in enumerate(rows) if index not in duplicate_indexes]
            for key, indexes in sorted(seen.items()):
                if len(indexes) > 1:
                    version_id, geography_id, when, series = key
                    issues.append(
                        self._issue(
                            "DUPLICATE_POPULATION_OBSERVATION",
                            "error",
                            "Multiple population observations share the same canonical key; "
                            "none were merged.",
                            version_id=version_id,
                            geography_id=geography_id,
                            revision=seen_observations[key][0].source_revision_id,
                            evidence=tuple(
                                evidence
                                for observation in seen_observations[key]
                                for evidence in _source_evidence(
                                    observation.source_revision_id,
                                    geography_id,
                                    observation.evidence,
                                )
                            ),
                            details={
                                "reference_date": when.isoformat(),
                                "series": series,
                                "row_count": len(indexes),
                            },
                        )
                    )
        rows.sort(
            key=lambda row: (
                str(row["geography_version_id"]),
                str(row["code"]),
                row["reference_date"],
                str(row["population_series"]),
            )
        )
        return rows, issues

    def _validate_crosswalks(
        self,
        references: GeographyReferenceService,
        edges: Sequence[CrosswalkEdge],
    ) -> tuple[tuple[CrosswalkEdge, ...], list[GeographyReconciliationIssue]]:
        valid: list[CrosswalkEdge] = []
        issues: list[GeographyReconciliationIssue] = []
        seen_ids: set[str] = set()
        split_weights: dict[tuple[str, str], list[float]] = defaultdict(list)
        for edge in sorted(edges, key=lambda item: item.crosswalk_id):
            if edge.crosswalk_id in seen_ids:
                issues.append(
                    self._issue(
                        "CROSSWALK_DUPLICATE",
                        "error",
                        "Duplicate crosswalk IDs were excluded; no edges were merged.",
                        version_id=edge.target_version_id,
                        geography_id=edge.source_geography_id,
                        evidence=edge.evidence,
                        details={"crosswalk_id": edge.crosswalk_id},
                    )
                )
                continue
            seen_ids.add(edge.crosswalk_id)
            if edge.weight is not None and not 0 <= edge.weight <= 1:
                issues.append(
                    self._issue(
                        "CROSSWALK_WEIGHT_INVALID",
                        "error",
                        "Crosswalk weight must be between zero and one.",
                        version_id=edge.target_version_id,
                        geography_id=edge.source_geography_id,
                        evidence=edge.evidence,
                        details={"crosswalk_id": edge.crosswalk_id},
                    )
                )
                continue
            try:
                references.get_version(edge.target_version_id)
                references.get_unit_in_version(edge.target_version_id, edge.target_geography_id)
                references.get_unit_by_id(edge.source_geography_id, edge.valid_from)
                if (
                    edge.review_status == "approved"
                    and edge.relation == "split"
                    and edge.weight is None
                ):
                    raise ContractViolation("approved split weight is required")
            except ContractViolation as error:
                issues.append(
                    self._issue(
                        "CROSSWALK_INVALID",
                        "error",
                        "Crosswalk was excluded because it failed versioned reference validation.",
                        version_id=edge.target_version_id,
                        geography_id=edge.source_geography_id,
                        evidence=edge.evidence,
                        details={
                            "crosswalk_id": edge.crosswalk_id,
                            "reason_code": getattr(error, "_instance_code", "CONTRACT_VIOLATION"),
                        },
                    )
                )
                continue
            if edge.review_status == "approved" and edge.relation == "split":
                split_weights[(edge.source_geography_id, edge.target_version_id)].append(
                    float(edge.weight)
                )
            if edge.review_status != "approved":
                issues.append(
                    self._issue(
                        "CROSSWALK_REVIEW_REQUIRED",
                        "warning",
                        "Unapproved crosswalk is retained for review but cannot resolve "
                        "a geography.",
                        version_id=edge.target_version_id,
                        geography_id=edge.source_geography_id,
                        evidence=edge.evidence,
                        details={
                            "crosswalk_id": edge.crosswalk_id,
                            "review_status": edge.review_status,
                        },
                    )
                )
            valid.append(edge)
        for (source_id, target_version_id), weights in sorted(split_weights.items()):
            if abs(sum(weights) - 1.0) > 1e-6:
                issues.append(
                    self._issue(
                        "CROSSWALK_WEIGHT_SUM_INVALID",
                        "error",
                        "Approved split crosswalk weights must sum to one; edges were excluded.",
                        version_id=target_version_id,
                        geography_id=source_id,
                        details={"weight_sum": sum(weights)},
                    )
                )
                valid = [
                    edge
                    for edge in valid
                    if not (
                        edge.source_geography_id == source_id
                        and edge.target_version_id == target_version_id
                        and edge.relation == "split"
                        and edge.review_status == "approved"
                    )
                ]
        return tuple(valid), issues

    @staticmethod
    def _issue(
        issue_type: str,
        severity: Literal["error", "warning", "info"],
        message: str,
        *,
        version_id: str | None = None,
        geography_id: str | None = None,
        code: str | None = None,
        revision: str | None = None,
        evidence: Sequence[EvidenceRef] = (),
        details: Mapping[str, object] | None = None,
    ) -> GeographyReconciliationIssue:
        revisions = (revision,) if revision else ()
        return GeographyReconciliationIssue(
            issue_type=issue_type,
            severity=severity,
            message=message,
            geography_version_id=version_id,
            geography_id=geography_id,
            code=code,
            source_revision_ids=revisions,
            evidence=tuple(evidence),
            details=dict(details or {}),
        )


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ContractViolation(
            "Geography date must be ISO formatted.", code="GEOGRAPHY_DATE_INVALID"
        ) from None


def _source_rows(
    records: pa.Table | Sequence[Mapping[str, object]], code_column: str
) -> list[Mapping[str, object]]:
    if isinstance(records, pa.Table):
        if code_column not in records.column_names:
            raise ContractViolation(
                "Boundary code column is required.", code="GEOGRAPHY_BOUNDARY_CODE_MISSING"
            )
        if not pa.types.is_string(
            records.schema.field(code_column).type
        ) and not pa.types.is_large_string(records.schema.field(code_column).type):
            raise ContractViolation(
                "Boundary code must arrive as text so leading zeroes cannot be lost.",
                code="GEOGRAPHY_CODE_NUMERIC_COERCION",
            )
        return records.to_pylist()
    return list(records)


def _source_evidence(
    revision: str, object_id: str, supplied: Sequence[EvidenceRef] = ()
) -> tuple[EvidenceRef, ...]:
    if supplied:
        return tuple(supplied)
    evidence_id = canonical_json_hash({"revision": revision, "object_id": object_id})[:32]
    return (
        EvidenceRef(
            evidence_id=f"geo-source-evidence-{evidence_id}",
            evidence_type="source_revision",
            object_id=object_id,
            source_revision_id=revision,
            label="SOURCE_REVISION",
            access_class="PUBLIC",
        ),
    )


def _coerce_evidence(values: Sequence[EvidenceRef]) -> tuple[EvidenceRef, ...]:
    return tuple(
        item if isinstance(item, EvidenceRef) else EvidenceRef.model_validate(item)
        for item in values
    )


def _model_json(model: object) -> object:
    return model.model_dump(mode="json") if hasattr(model, "model_dump") else _jsonable(model)


def _jsonable(value: object) -> object:
    if isinstance(value, (date,)):
        return value.isoformat()
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if is_dataclass(value):
        return _jsonable(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, bytes):
        return value.hex()
    return value


def _empty_table(schema: pa.Schema) -> pa.Table:
    return pa.Table.from_pylist([], schema=schema)


def _unit_table(units: Sequence[GeographyUnit], versions: Sequence[GeographyVersion]) -> pa.Table:
    by_id: dict[str, list[GeographyUnit]] = defaultdict(list)
    for unit in units:
        by_id[unit.geography_id].append(unit)
    version_map = {item.geography_version_id: item for item in versions}
    rows = []
    for geography_id, candidates in sorted(by_id.items()):
        selected = max(
            candidates,
            key=lambda item: (
                version_map[item.geography_version_id].status == "current",
                item.valid_from or date.min,
                item.geography_version_id,
            ),
        )
        rows.append(
            {
                "geography_id": geography_id,
                "country_code": "COL",
                "geography_level": selected.level,
                "parent_geography_id": selected.parent_geography_id,
                "current_preferred_name": selected.name,
                "status": "current"
                if version_map[selected.geography_version_id].status == "current"
                else "historical",
            }
        )
    return pa.Table.from_pylist(rows)


def _version_table(
    units: Sequence[GeographyUnit], versions: Sequence[GeographyVersion]
) -> pa.Table:
    version_map = {item.geography_version_id: item for item in versions}
    rows = [
        {
            "geography_version_id": unit.geography_version_id,
            "geography_id": unit.geography_id,
            "scheme": unit.scheme,
            "code": unit.code,
            "name": unit.name,
            "geography_level": unit.level,
            "parent_geography_id": unit.parent_geography_id,
            "effective_from": unit.valid_from,
            "effective_to": unit.valid_to,
            "source_revision_id": str(version_map[unit.geography_version_id].source_revision_id),
            "review_status": "approved"
            if version_map[unit.geography_version_id].status in {"current", "superseded"}
            else "proposed",
        }
        for unit in units
    ]
    return pa.Table.from_pylist(rows)


def _identifier_table(identifiers: Sequence[GeographyIdentifier]) -> pa.Table:
    return pa.Table.from_pylist(
        [
            {
                "geography_identifier_id": item.geography_identifier_id,
                "geography_id": item.geography_id,
                "identifier_scheme": item.scheme,
                "identifier_value": item.value,
                "valid_from": item.valid_from,
                "valid_to": item.valid_to,
                "source_revision_id": item.source_revision_id,
                "assertion_type": item.assertion_type,
            }
            for item in identifiers
        ]
    )


def _boundary_table(rows: Sequence[Mapping[str, object]]) -> pa.Table:
    return pa.Table.from_pylist(
        list(rows),
        schema=pa.schema(
            [
                ("geography_version_id", pa.string()),
                ("geography_id", pa.string()),
                ("scheme", pa.string()),
                ("code", pa.string()),
                ("name", pa.string()),
                ("level", pa.string()),
                ("parent_geography_id", pa.string()),
                ("source_record_id", pa.string()),
                ("source_revision_id", pa.string()),
                ("source_crs", pa.string()),
                ("boundary_fingerprint", pa.string()),
                ("evidence_ids", pa.list_(pa.string())),
            ]
        ),
    )


def _population_table(rows: Sequence[Mapping[str, object]]) -> pa.Table:
    return pa.Table.from_pylist(
        list(rows),
        schema=pa.schema(
            [
                ("geography_version_id", pa.string()),
                ("geography_id", pa.string()),
                ("scheme", pa.string()),
                ("code", pa.string()),
                ("level", pa.string()),
                ("reference_date", pa.date32()),
                ("population_value", pa.float64()),
                ("population_series", pa.string()),
                ("source_revision_id", pa.string()),
                ("evidence_ids", pa.list_(pa.string())),
            ]
        ),
    )


def _profile_table(
    units: Sequence[GeographyUnit],
    versions: Sequence[GeographyVersion],
    population_rows: Sequence[Mapping[str, object]],
    issues: Sequence[GeographyReconciliationIssue],
) -> pa.Table:
    version_map = {item.geography_version_id: item for item in versions}
    population_by_unit: dict[tuple[str, str], list[Mapping[str, object]]] = defaultdict(list)
    for row in population_rows:
        population_by_unit[(str(row["geography_version_id"]), str(row["geography_id"]))].append(row)
    issue_by_unit: dict[str, list[GeographyReconciliationIssue]] = defaultdict(list)
    for issue in issues:
        if issue.geography_id:
            issue_by_unit[issue.geography_id].append(issue)
    history_count: dict[str, int] = defaultdict(int)
    for unit in units:
        history_count[unit.geography_id] += 1
    rows: list[dict[str, object]] = []
    for unit in units:
        observations = population_by_unit.get(
            (unit.geography_version_id, unit.geography_id), [None]
        )
        for observation in observations:
            caveats = []
            if history_count[unit.geography_id] > 1:
                caveats.append("CROSS_PERIOD_COMPARABILITY_REQUIRES_VERSION_AWARE_ANALYSIS")
            if observation is None:
                caveats.append("POPULATION_NOT_AVAILABLE")
            elif observation["population_series"] == "projection":
                caveats.append("POPULATION_IS_A_PROJECTION")
            caveats.extend(
                issue.issue_type
                for issue in issue_by_unit.get(unit.geography_id, ())
                if issue.severity in {"error", "warning"}
            )
            source_revision_ids = [str(version_map[unit.geography_version_id].source_revision_id)]
            evidence_ids = [f"revision:{source_revision_ids[0]}"]
            if observation is not None:
                source_revision_ids.append(str(observation["source_revision_id"]))
                evidence_ids.extend(str(item) for item in observation["evidence_ids"])
            payload = {
                "geography_id": unit.geography_id,
                "geography_version_id": unit.geography_version_id,
                "scheme": unit.scheme,
                "code": unit.code,
                "name": unit.name,
                "level": unit.level,
                "parent_geography_id": unit.parent_geography_id,
                "reference_date": observation["reference_date"]
                if observation is not None
                else None,
                "population_value": observation["population_value"]
                if observation is not None
                else None,
                "population_series": observation["population_series"]
                if observation is not None
                else None,
                "geography_source_revision_id": source_revision_ids[0],
                "population_source_revision_id": source_revision_ids[-1]
                if observation is not None
                else None,
                "source_revision_ids": sorted(set(source_revision_ids)),
                "comparable": history_count[unit.geography_id] == 1,
                "caveats": sorted(set(caveats)),
                "evidence_ids": sorted(set(evidence_ids)),
            }
            payload["profile_hash"] = canonical_json_hash(_jsonable(payload))
            rows.append(payload)
    rows.sort(
        key=lambda row: (
            str(row["geography_version_id"]),
            str(row["code"]),
            str(row["reference_date"]),
            str(row["population_series"]),
        )
    )
    return pa.Table.from_pylist(
        rows,
        schema=pa.schema(
            [
                ("geography_id", pa.string()),
                ("geography_version_id", pa.string()),
                ("scheme", pa.string()),
                ("code", pa.string()),
                ("name", pa.string()),
                ("level", pa.string()),
                ("parent_geography_id", pa.string()),
                ("reference_date", pa.date32()),
                ("population_value", pa.float64()),
                ("population_series", pa.string()),
                ("geography_source_revision_id", pa.string()),
                ("population_source_revision_id", pa.string()),
                ("source_revision_ids", pa.list_(pa.string())),
                ("comparable", pa.bool_()),
                ("caveats", pa.list_(pa.string())),
                ("evidence_ids", pa.list_(pa.string())),
                ("profile_hash", pa.string()),
            ]
        ),
    )


def _crosswalk_table(edges: Sequence[CrosswalkEdge]) -> pa.Table:
    return pa.Table.from_pylist(
        [
            {
                "geography_crosswalk_id": item.crosswalk_id,
                "source_geography_id": item.source_geography_id,
                "target_version_id": item.target_version_id,
                "target_geography_id": item.target_geography_id,
                "relation": item.relation,
                "weight": item.weight,
                "method": item.method,
                "review_status": item.review_status,
                "source_revision_id": next(
                    (
                        str(evidence.source_revision_id)
                        for evidence in item.evidence
                        if evidence.source_revision_id
                    ),
                    None,
                ),
            }
            for item in edges
        ]
    )


def _issue_table(issues: Sequence[GeographyReconciliationIssue]) -> pa.Table:
    return pa.Table.from_pylist(
        [
            {
                "issue_id": item.issue_id,
                "issue_type": item.issue_type,
                "severity": item.severity,
                "message": item.message,
                "geography_version_id": item.geography_version_id,
                "geography_id": item.geography_id,
                "code": item.code,
                "source_revision_ids": list(item.source_revision_ids),
                "evidence_ids": [evidence.evidence_id for evidence in item.evidence],
                "details_json": json.dumps(
                    _jsonable(item.details),
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                ),
            }
            for item in issues
        ]
    )


__all__ = [
    "BoundarySource",
    "CanonicalGeographyBackbone",
    "CanonicalGeographyBackboneBuilder",
    "GeographyReconciliationIssue",
    "PopulationObservation",
]
