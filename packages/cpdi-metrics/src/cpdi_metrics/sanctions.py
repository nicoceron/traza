"""Safe P15 projection for analyst-reviewed OFAC match candidates.

The P12 normalizer is the only input boundary for this model.  Its source
candidate identifier and designated name are consumed only to derive a stable
opaque reference; neither value is emitted by the gold contract.  This module
does not match an analyst subject, resolve an entity, or make an adverse
finding.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal

import polars as pl

from cpdi_contracts import ContractViolation, CuratedBuildContext

from .contracts import (
    OFAC_SANCTIONS_MATCH_CANDIDATE_TABLE_CONTRACT,
)
from .curation import CuratedModel

OFAC_SOURCE_SYSTEM_ID = "ofac-sanctions-list-service"
OFAC_SOURCE_TABLE = "silver.ofac_match_candidates"
OFAC_GOLD_TABLE = "gold.ofac_sanctions_match_candidates"
OFAC_SANCTIONS_MATCH_CANDIDATE_MODEL_ID = "ofac_sanctions_match_candidates"
OFAC_SANCTIONS_MATCH_CANDIDATE_MODEL_VERSION = "1.0.0"
OFAC_MATCH_STATUS = "candidate_only"
OFAC_REVIEW_STATUS = "review_required"
OFAC_PROMOTION_STATUS = "source_pending"
OFAC_ENTITY_RESOLUTION_STATUS = "unresolved"
OFAC_ENTITY_RESOLUTION_METHOD = "candidate_only_no_merge"
OFAC_MATCH_REASON_CODES = (
    "source_list_entry_only",
    "no_subject_match_performed",
)
_QUALITY_STATUSES = frozenset({"pass", "warning", "pending_review"})
_EVIDENCE_TYPES = frozenset({"source_revision", "source_manifest", "query_execution"})
_RECORD_STATUSES = frozenset({"match_candidate", "review_required"})
_REQUIRED_SOURCE_COLUMNS = frozenset(
    {
        "source_system_id",
        "candidate_id",
        "candidate_name",
        "candidate_type",
        "programs",
        "match_status",
        "quality_status",
        "record_status",
        "source_asset_id",
        "source_revision_id",
        "evidence_id",
        "evidence_type",
        "entity_resolution_status",
        "entity_resolution_method",
        "source_row_number",
        "normalization_version",
    }
)
_FORBIDDEN_SOURCE_FIELD_PARTS = frozenset(
    {
        "email",
        "phone",
        "address",
        "cedula",
        "birth",
        "national_id",
        "document_number",
        "bank_account",
        "account_number",
    }
)

SourceFrameLoader = Callable[[CuratedBuildContext], Mapping[str, pl.LazyFrame]]


@dataclass(frozen=True, slots=True)
class SanctionsMatchCandidate:
    """Typed, non-adverse output row for one OFAC source-list candidate."""

    candidate_ref: str
    candidate_type: str
    programs: tuple[str, ...]
    match_status: Literal["candidate_only"]
    match_reason_codes: tuple[str, ...]
    review_status: Literal["review_required"]
    promotion_status: Literal["source_pending"]
    quality_status: Literal["pass", "warning", "pending_review"]
    entity_resolution_status: Literal["unresolved"]
    entity_resolution_method: Literal["candidate_only_no_merge"]
    source_system_id: str
    source_asset_id: str
    source_revision_id: str
    evidence_id: str
    evidence_type: Literal["source_revision", "source_manifest", "query_execution"]
    source_row_number: int
    normalization_version: str

    def to_row(self) -> dict[str, object]:
        """Return only the safe gold fields; raw source identity is excluded."""

        return {
            "candidate_ref": self.candidate_ref,
            "candidate_type": self.candidate_type,
            "programs": list(self.programs),
            "match_status": self.match_status,
            "match_reason_codes": list(self.match_reason_codes),
            "review_status": self.review_status,
            "promotion_status": self.promotion_status,
            "quality_status": self.quality_status,
            "entity_resolution_status": self.entity_resolution_status,
            "entity_resolution_method": self.entity_resolution_method,
            "source_system_id": self.source_system_id,
            "source_asset_id": self.source_asset_id,
            "source_revision_id": self.source_revision_id,
            "evidence_id": self.evidence_id,
            "evidence_type": self.evidence_type,
            "source_row_number": self.source_row_number,
            "normalization_version": self.normalization_version,
        }


def _fail(code: str) -> None:
    raise ContractViolation(
        "OFAC candidate failed the safe gold projection contract.",
        code=code,
    )


def _text(row: Mapping[str, object], field: str) -> str:
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        _fail("OFAC_CANDIDATE_REQUIRED_FIELD_INVALID")
    return value.strip()


def _programs(row: Mapping[str, object]) -> tuple[str, ...]:
    value = row.get("programs")
    if isinstance(value, str):
        values = (value.strip(),)
    elif isinstance(value, (list, tuple)):
        if not value or any(not isinstance(item, str) or not item.strip() for item in value):
            _fail("OFAC_CANDIDATE_PROGRAMS_INVALID")
        values = tuple(item.strip() for item in value)
    else:
        values = ()
    if not values or any(not item for item in values):
        _fail("OFAC_CANDIDATE_PROGRAMS_INVALID")
    return values


def _opaque_candidate_ref(source_revision_id: str, candidate_id: str, candidate_name: str) -> str:
    """Derive a stable opaque reference without emitting source identity fields."""

    material = "\x1f".join(
        (
            "cpdi-ofac-candidate-ref-v1",
            source_revision_id,
            candidate_id,
            candidate_name,
        )
    )
    return f"ofac_candidate_{hashlib.sha256(material.encode('utf-8')).hexdigest()}"


def project_ofac_normalized_row(row: Mapping[str, object]) -> SanctionsMatchCandidate:
    """Project one already-normalized P12 row into a safe P15 candidate row.

    The function deliberately accepts the raw source identity fields only as
    transient inputs for the opaque reference.  It rejects any source row
    that has already been marked as a match, resolved, merged, or approved.
    """

    source_system_id = _text(row, "source_system_id")
    if source_system_id != OFAC_SOURCE_SYSTEM_ID:
        _fail("OFAC_CANDIDATE_SOURCE_SYSTEM_INVALID")
    candidate_id = _text(row, "candidate_id")
    candidate_name = _text(row, "candidate_name")
    candidate_type = _text(row, "candidate_type")
    source_revision_id = _text(row, "source_revision_id")
    match_status = _text(row, "match_status")
    if match_status != OFAC_MATCH_STATUS:
        _fail("OFAC_CANDIDATE_MATCH_STATUS_INVALID")
    quality_status = _text(row, "quality_status")
    if quality_status not in _QUALITY_STATUSES:
        _fail("OFAC_CANDIDATE_QUALITY_STATUS_INVALID")
    record_status = _text(row, "record_status")
    if record_status not in _RECORD_STATUSES:
        _fail("OFAC_CANDIDATE_RECORD_STATUS_INVALID")
    entity_resolution_status = _text(row, "entity_resolution_status")
    entity_resolution_method = _text(row, "entity_resolution_method")
    if (
        entity_resolution_status != OFAC_ENTITY_RESOLUTION_STATUS
        or entity_resolution_method != OFAC_ENTITY_RESOLUTION_METHOD
    ):
        _fail("OFAC_CANDIDATE_ENTITY_RESOLUTION_INVALID")
    evidence_type = _text(row, "evidence_type")
    if evidence_type not in _EVIDENCE_TYPES:
        _fail("OFAC_CANDIDATE_EVIDENCE_TYPE_INVALID")
    source_row_number = row.get("source_row_number")
    if (
        not isinstance(source_row_number, int)
        or isinstance(source_row_number, bool)
        or source_row_number < 1
    ):
        _fail("OFAC_CANDIDATE_ROW_NUMBER_INVALID")

    return SanctionsMatchCandidate(
        candidate_ref=_opaque_candidate_ref(source_revision_id, candidate_id, candidate_name),
        candidate_type=candidate_type,
        programs=_programs(row),
        match_status="candidate_only",
        match_reason_codes=OFAC_MATCH_REASON_CODES,
        review_status="review_required",
        promotion_status="source_pending",
        quality_status=quality_status,  # type: ignore[arg-type]
        entity_resolution_status="unresolved",
        entity_resolution_method="candidate_only_no_merge",
        source_system_id=source_system_id,
        source_asset_id=_text(row, "source_asset_id"),
        source_revision_id=source_revision_id,
        evidence_id=_text(row, "evidence_id"),
        evidence_type=evidence_type,  # type: ignore[arg-type]
        source_row_number=source_row_number,
        normalization_version=_text(row, "normalization_version"),
    )


def _field_parts(name: str) -> set[str]:
    normalized = re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")
    return set(normalized.split("_")) | {normalized}


def _transform(frames: Mapping[str, pl.LazyFrame], context: CuratedBuildContext) -> pl.LazyFrame:
    if OFAC_SOURCE_TABLE not in frames:
        _fail("OFAC_CANDIDATE_SOURCE_FRAME_MISSING")
    if len(context.source_revision_ids) != 1:
        _fail("OFAC_CANDIDATE_SOURCE_REVISION_AMBIGUOUS")
    if OFAC_SOURCE_TABLE not in {item.table_name for item in context.source_snapshots}:
        _fail("OFAC_CANDIDATE_SOURCE_SNAPSHOT_MISSING")

    frame = frames[OFAC_SOURCE_TABLE]
    schema = frame.collect_schema()
    columns = set(schema.names())
    missing = _REQUIRED_SOURCE_COLUMNS - columns
    if missing:
        _fail("OFAC_CANDIDATE_SOURCE_SCHEMA_INVALID")
    if any(
        _FORBIDDEN_SOURCE_FIELD_PARTS.intersection(_field_parts(name))
        for name in columns
        if name not in {"candidate_id", "candidate_name"}
    ):
        _fail("OFAC_CANDIDATE_PII_SOURCE_COLUMN_REJECTED")
    if columns - _REQUIRED_SOURCE_COLUMNS:
        _fail("OFAC_CANDIDATE_SOURCE_SCHEMA_INVALID")

    expected_revision = str(context.source_revision_ids[0])
    candidates: list[SanctionsMatchCandidate] = []
    for row in frame.collect(engine="streaming").to_dicts():
        candidate = project_ofac_normalized_row(row)
        if candidate.source_revision_id != expected_revision:
            _fail("OFAC_CANDIDATE_SOURCE_REVISION_MISMATCH")
        candidates.append(candidate)
    if not candidates:
        _fail("OFAC_CANDIDATE_SOURCE_EMPTY")
    refs = [item.candidate_ref for item in candidates]
    if len(refs) != len(set(refs)):
        _fail("OFAC_CANDIDATE_DUPLICATE_REFERENCE")

    values = {
        name: [item.to_row()[name] for item in candidates]
        for name in (
            column.name for column in OFAC_SANCTIONS_MATCH_CANDIDATE_TABLE_CONTRACT.columns
        )
    }
    return pl.DataFrame(values).lazy()


class SanctionsMatchCandidateModel(CuratedModel):
    """P15 silver-to-gold model for review-only OFAC candidate records."""

    def __init__(self, source_loader: SourceFrameLoader) -> None:
        super().__init__(
            model_id=OFAC_SANCTIONS_MATCH_CANDIDATE_MODEL_ID,
            version=OFAC_SANCTIONS_MATCH_CANDIDATE_MODEL_VERSION,
            output_contract=OFAC_SANCTIONS_MATCH_CANDIDATE_TABLE_CONTRACT,
            source_loader=source_loader,
            transform=_transform,
        )


def sanctions_match_candidate_model(
    source_loader: SourceFrameLoader,
) -> SanctionsMatchCandidateModel:
    """Create the OFAC candidate model with an injected P06 source loader."""

    return SanctionsMatchCandidateModel(source_loader)


__all__ = [
    "OFAC_ENTITY_RESOLUTION_METHOD",
    "OFAC_ENTITY_RESOLUTION_STATUS",
    "OFAC_GOLD_TABLE",
    "OFAC_MATCH_REASON_CODES",
    "OFAC_MATCH_STATUS",
    "OFAC_PROMOTION_STATUS",
    "OFAC_REVIEW_STATUS",
    "OFAC_SANCTIONS_MATCH_CANDIDATE_MODEL_ID",
    "OFAC_SANCTIONS_MATCH_CANDIDATE_MODEL_VERSION",
    "OFAC_SOURCE_SYSTEM_ID",
    "OFAC_SOURCE_TABLE",
    "SanctionsMatchCandidate",
    "SanctionsMatchCandidateModel",
    "project_ofac_normalized_row",
    "sanctions_match_candidate_model",
]
