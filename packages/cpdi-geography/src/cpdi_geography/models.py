"""Internal immutable records used by the P14 composition boundary."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Literal, Protocol

import pyarrow as pa

from cpdi_contracts import EvidenceRef, GeographyUnit, MetricResult, ObjectRef


@dataclass(frozen=True)
class GeographyIdentifier:
    geography_identifier_id: str
    geography_id: str
    scheme: str
    value: str
    valid_from: date | None
    valid_to: date | None
    source_revision_id: str
    assertion_type: Literal["SOURCE", "DERIVED", "PROPOSED", "REVIEWED"] = "SOURCE"


@dataclass(frozen=True)
class CrosswalkEdge:
    crosswalk_id: str
    source_geography_id: str
    target_version_id: str
    target_geography_id: str
    relation: Literal["same", "split", "merge", "overlap", "unknown"]
    weight: float | None
    method: str
    review_status: Literal["proposed", "approved", "rejected"]
    evidence: tuple[EvidenceRef, ...] = ()
    valid_from: date | None = None
    valid_to: date | None = None


@dataclass(frozen=True)
class GeometryRevisionRecord:
    geometry_revision_id: str
    source_revision_id: str
    geography_version_id: str | None
    table: pa.Table = field(repr=False, compare=False)
    geometry_column: str
    source_crs: str | None
    source_record_id_column: str
    expected_area_m2: float | None = None
    area_relative_tolerance: float = 0.02
    evidence: tuple[EvidenceRef, ...] = ()


@dataclass(frozen=True)
class BoundaryChange:
    geography_id: str
    from_version_id: str
    to_version_id: str
    change_types: tuple[Literal["added", "removed", "geometry", "code", "hierarchy", "name"], ...]
    comparable: bool
    evidence: tuple[EvidenceRef, ...] = ()


class ArtifactPublisher(Protocol):
    def __call__(self, path: Path, content_type: str) -> ObjectRef: ...


class MetricProfileProvider(Protocol):
    def __call__(
        self,
        geography: GeographyUnit,
        as_of: date | None,
    ) -> Sequence[MetricResult]: ...


__all__ = [
    "ArtifactPublisher",
    "BoundaryChange",
    "CrosswalkEdge",
    "GeographyIdentifier",
    "GeometryRevisionRecord",
    "MetricProfileProvider",
]
