"""Geography unit, version, crosswalk, and boundary-reference models.

All models use Pydantic v2 with ``extra="forbid"`` and ``frozen=True``.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cpdi_contracts.evidence import EvidenceReference
from cpdi_contracts.ids import HashRef, ObjectRef, RevisionId

# ---------------------------------------------------------------------------
# Geography unit
# ---------------------------------------------------------------------------


class GeographyUnit(BaseModel):
    """A single geography unit within a versioned scheme."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    geography_id: str
    scheme: str
    code: str
    name: str
    level: str
    parent_geography_id: str | None
    valid_from: date | None
    valid_to: date | None
    geography_version_id: str


# ---------------------------------------------------------------------------
# Geography version
# ---------------------------------------------------------------------------


class GeographyVersion(BaseModel):
    """A versioned set of geography units from a source revision."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    geography_version_id: str
    scheme: str
    label: str
    valid_from: date | None
    valid_to: date | None
    source_revision_id: RevisionId
    boundary_object: ObjectRef | None
    status: Literal["draft", "current", "superseded"]


# ---------------------------------------------------------------------------
# Crosswalk candidate and crosswalk
# ---------------------------------------------------------------------------


class CrosswalkCandidate(BaseModel):
    """A single candidate mapping in a geography crosswalk."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    target_geography_id: str
    weight: float | None = Field(default=None, ge=0)
    relation: Literal["same", "split", "merge", "overlap", "unknown"]
    evidence: list[EvidenceReference]


class GeographyCrosswalk(BaseModel):
    """A crosswalk result mapping a source geography to target-version candidates.

    Corresponds to ``CrosswalkResult`` in the spec.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_geography_id: str
    target_version_id: str
    status: Literal["resolved", "ambiguous", "unresolved"]
    candidates: list[CrosswalkCandidate]


# ---------------------------------------------------------------------------
# Boundary reference
# ---------------------------------------------------------------------------


class BoundaryReference(BaseModel):
    """A reference to a boundary geometry artifact for a geography version."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    boundary_id: str
    geography_version_id: str
    geography_id: str
    object_ref: ObjectRef
    source_revision_id: RevisionId
    crs: str
    geometry_type: str | None
    bounds: tuple[float, float, float, float] | None
    schema_hash: HashRef | None = None
