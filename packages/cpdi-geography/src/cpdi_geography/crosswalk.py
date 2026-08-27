"""Explicit reviewed geography crosswalk resolution."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import date

from cpdi_contracts import (
    ContractViolation,
    CrosswalkCandidate,
    CrosswalkRequest,
    CrosswalkResult,
    EvidenceRef,
    NotFound,
    ReadContext,
    canonical_json_hash,
)

from .models import CrosswalkEdge
from .repository import GeographyReferenceService


def _active(start: date | None, end: date | None, when: date | None) -> bool:
    return when is None or ((start is None or start <= when) and (end is None or when <= end))


class GeographyCrosswalkService:
    """Map only by curated stable identity or an approved explicit edge."""

    def __init__(
        self,
        references: GeographyReferenceService,
        edges: Sequence[CrosswalkEdge],
    ) -> None:
        self._references = references
        self._edges = tuple(edges)
        self._validate()

    def _validate(self) -> None:
        seen: set[str] = set()
        split_weights: dict[tuple[str, str], list[float]] = defaultdict(list)
        for edge in self._edges:
            if edge.crosswalk_id in seen:
                raise ContractViolation(
                    "Crosswalk edge ID is duplicated.", code="GEOGRAPHY_CROSSWALK_DUPLICATE"
                )
            seen.add(edge.crosswalk_id)
            self._references.get_version(edge.target_version_id)
            self._references.get_unit_in_version(edge.target_version_id, edge.target_geography_id)
            self._references.get_unit_by_id(edge.source_geography_id, edge.valid_from)
            if edge.valid_from and edge.valid_to and edge.valid_from > edge.valid_to:
                raise ContractViolation(
                    "Crosswalk edge has an impossible effective range.",
                    code="GEOGRAPHY_CROSSWALK_RANGE_INVALID",
                )
            if edge.weight is not None and not 0 <= edge.weight <= 1:
                raise ContractViolation(
                    "Crosswalk weight must be between zero and one.",
                    code="GEOGRAPHY_CROSSWALK_WEIGHT_INVALID",
                )
            if edge.review_status == "approved" and edge.relation == "split":
                if edge.weight is None:
                    raise ContractViolation(
                        "Approved split edges require explicit weights.",
                        code="GEOGRAPHY_CROSSWALK_WEIGHT_REQUIRED",
                    )
                split_weights[(edge.source_geography_id, edge.target_version_id)].append(
                    edge.weight
                )
        for weights in split_weights.values():
            if abs(sum(weights) - 1.0) > 1e-6:
                raise ContractViolation(
                    "Approved split weights must sum to one.",
                    code="GEOGRAPHY_CROSSWALK_WEIGHT_SUM_INVALID",
                )

    def _identity_evidence(self, request: CrosswalkRequest) -> EvidenceRef:
        seed = request.model_dump(mode="json")
        version = self._references.get_version(request.target_version_id)
        return EvidenceRef(
            evidence_id=f"geo-crosswalk-evidence-{canonical_json_hash(seed)[:32]}",
            evidence_type="source_revision",
            object_id=request.source_geography_id,
            source_revision_id=version.source_revision_id,
            label="STABLE_GEOGRAPHY_ID_IN_TARGET_VERSION",
            access_class="PUBLIC",
        )

    def map(self, request: CrosswalkRequest, context: ReadContext) -> CrosswalkResult:
        del context
        self._references.get_version(request.target_version_id)
        self._references.get_unit_by_id(request.source_geography_id, request.reference_date)
        try:
            self._references.get_unit_in_version(
                request.target_version_id, request.source_geography_id
            )
        except NotFound:
            pass
        else:
            return CrosswalkResult(
                source_geography_id=request.source_geography_id,
                target_version_id=request.target_version_id,
                status="resolved",
                candidates=[
                    CrosswalkCandidate(
                        target_geography_id=request.source_geography_id,
                        weight=1.0,
                        relation="same",
                        evidence=[self._identity_evidence(request)],
                    )
                ],
            )
        edges = [
            edge
            for edge in self._edges
            if edge.source_geography_id == request.source_geography_id
            and edge.target_version_id == request.target_version_id
            and edge.review_status == "approved"
            and _active(edge.valid_from, edge.valid_to, request.reference_date)
        ]
        edges.sort(key=lambda item: (item.target_geography_id, item.crosswalk_id))
        candidates = [
            CrosswalkCandidate(
                target_geography_id=edge.target_geography_id,
                weight=edge.weight,
                relation=edge.relation,
                evidence=list(edge.evidence),
            )
            for edge in edges
        ]
        if not candidates:
            status = "unresolved"
        elif len(candidates) == 1:
            status = "resolved"
        else:
            status = "ambiguous"
        return CrosswalkResult(
            source_geography_id=request.source_geography_id,
            target_version_id=request.target_version_id,
            status=status,
            candidates=candidates,
        )

    def comparability_caveats(self, geography_id: str) -> tuple[str, ...]:
        relations = {
            edge.relation
            for edge in self._edges
            if edge.source_geography_id == geography_id and edge.review_status == "approved"
        }
        caveats = []
        if relations.intersection({"split", "merge", "overlap", "unknown"}):
            caveats.append("CROSS_PERIOD_COMPARABILITY_REQUIRES_APPROVED_WEIGHTING")
        if any(edge.review_status == "proposed" for edge in self._edges):
            caveats.append("PROPOSED_CROSSWALKS_ARE_NOT_USED")
        return tuple(caveats)


__all__ = ["GeographyCrosswalkService"]
