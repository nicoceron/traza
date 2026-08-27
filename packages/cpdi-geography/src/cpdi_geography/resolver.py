"""Deterministic code-first geography resolution with review-only name aids."""

from __future__ import annotations

from collections.abc import Sequence
from difflib import SequenceMatcher

from cpdi_contracts import (
    EvidenceRef,
    GeographyCandidate,
    GeographyResolution,
    GeographyResolutionRequest,
    ReadContext,
    ResourceLimitExceeded,
    RunContext,
    canonical_json_hash,
)

from .repository import GeographyReferenceService, normalize_geography_text


class GeographyResolver:
    RULE_VERSION = "geography-code-date-name-candidates-v1"

    def __init__(
        self,
        references: GeographyReferenceService,
        *,
        max_name_candidates: int = 10,
        minimum_name_score: float = 0.55,
        max_batch_size: int = 10_000,
    ) -> None:
        if not 1 <= max_name_candidates <= 100:
            raise ValueError("max_name_candidates must be between 1 and 100")
        if not 0 <= minimum_name_score <= 1:
            raise ValueError("minimum_name_score must be between 0 and 1")
        self._references = references
        self._max_name_candidates = max_name_candidates
        self._minimum_name_score = minimum_name_score
        self._max_batch_size = max_batch_size

    def _candidate(self, unit, score: float, rule: str) -> GeographyCandidate:
        version = self._references.get_version(unit.geography_version_id)
        evidence_seed = {
            "geography_id": unit.geography_id,
            "rule": rule,
            "source_revision_id": str(version.source_revision_id),
            "version": unit.geography_version_id,
        }
        evidence = EvidenceRef(
            evidence_id=f"geo-evidence-{canonical_json_hash(evidence_seed)[:32]}",
            evidence_type="source_revision",
            object_id=unit.geography_id,
            source_revision_id=version.source_revision_id,
            label=rule,
            access_class="PUBLIC",
        )
        return GeographyCandidate(
            geography_version_id=unit.geography_version_id,
            scheme=unit.scheme,
            code=unit.code,
            name=unit.name,
            score=round(score, 6),
            evidence=[evidence],
        )

    def resolve(
        self,
        request: GeographyResolutionRequest,
        context: ReadContext,
    ) -> GeographyResolution:
        del context
        literal = request.value.strip()
        explicit_code = request.code.strip() if request.code else None
        inferred_code = literal if literal.isdigit() else None
        code = explicit_code or inferred_code
        if not literal and not code:
            return GeographyResolution(
                input_value=request.value,
                reference_date=request.reference_date,
                status="invalid",
                selected=None,
                candidates=[],
                rule_version=self.RULE_VERSION,
            )
        if code is not None:
            units = self._references.units_for_code(
                request.scheme.upper() if request.scheme else None,
                code,
                request.reference_date,
                parent_code=request.parent_code,
            )
            candidates = [
                self._candidate(
                    unit,
                    1.0,
                    (
                        "EXACT_CODE_EFFECTIVE_DATE"
                        if request.reference_date is not None
                        else "EXACT_CODE_NO_EFFECTIVE_DATE"
                    ),
                )
                for unit in units
            ]
            if len(candidates) == 1:
                return GeographyResolution(
                    input_value=request.value,
                    reference_date=request.reference_date,
                    status="resolved",
                    selected=candidates[0],
                    candidates=candidates,
                    rule_version=self.RULE_VERSION,
                )
            if candidates:
                stable_ids = {unit.geography_id for unit in units}
                if len(stable_ids) == 1 and request.reference_date is None:
                    current = [
                        pair
                        for pair in zip(units, candidates, strict=True)
                        if self._references.get_version(pair[0].geography_version_id).status
                        == "current"
                    ]
                    if len(current) == 1:
                        return GeographyResolution(
                            input_value=request.value,
                            reference_date=None,
                            status="resolved",
                            selected=current[0][1],
                            candidates=candidates,
                            rule_version=self.RULE_VERSION,
                        )
                return GeographyResolution(
                    input_value=request.value,
                    reference_date=request.reference_date,
                    status="ambiguous",
                    selected=None,
                    candidates=candidates,
                    rule_version=self.RULE_VERSION,
                )
            if not literal or literal == code:
                return GeographyResolution(
                    input_value=request.value,
                    reference_date=request.reference_date,
                    status="unresolved",
                    selected=None,
                    candidates=[],
                    rule_version=self.RULE_VERSION,
                )
        return self._name_candidates(request)

    def _name_candidates(self, request: GeographyResolutionRequest) -> GeographyResolution:
        query = normalize_geography_text(request.value)
        if not query:
            return GeographyResolution(
                input_value=request.value,
                reference_date=request.reference_date,
                status="invalid",
                selected=None,
                candidates=[],
                rule_version=self.RULE_VERSION,
            )
        scored = []
        for unit in self._references.all_units():
            if request.scheme and unit.scheme != request.scheme.upper():
                continue
            if request.reference_date is not None:
                active = self._references.units_for_code(
                    unit.scheme, unit.code, request.reference_date
                )
                if unit not in active:
                    continue
            if request.parent_code is not None:
                if unit.parent_geography_id is None:
                    continue
                parent = self._references.get_unit_by_id(
                    unit.parent_geography_id, request.reference_date
                )
                if parent.code != request.parent_code:
                    continue
            normalized_name = normalize_geography_text(unit.name)
            if normalized_name == query:
                score = 0.95
            elif normalized_name.startswith(query) or query.startswith(normalized_name):
                score = 0.8
            else:
                score = SequenceMatcher(None, query, normalized_name).ratio()
            if request.parent_code is not None:
                score = min(score + 0.04, 0.99)
            if score >= self._minimum_name_score:
                scored.append((score, unit))
        scored.sort(
            key=lambda pair: (
                -pair[0],
                pair[1].scheme,
                pair[1].code,
                pair[1].geography_version_id,
            )
        )
        candidates = [
            self._candidate(unit, score, "NORMALIZED_NAME_REVIEW_REQUIRED")
            for score, unit in scored[: self._max_name_candidates]
        ]
        return GeographyResolution(
            input_value=request.value,
            reference_date=request.reference_date,
            status="ambiguous" if candidates else "unresolved",
            selected=None,
            candidates=candidates,
            rule_version=self.RULE_VERSION,
        )

    def resolve_batch(
        self,
        requests: Sequence[GeographyResolutionRequest],
        context: RunContext,
    ) -> tuple[GeographyResolution, ...]:
        if len(requests) > self._max_batch_size:
            raise ResourceLimitExceeded(
                "Geography resolution batch exceeds the configured cap.",
                code="GEOGRAPHY_BATCH_LIMIT_EXCEEDED",
            )
        read_context = ReadContext(trace_id=context.trace_id)
        return tuple(self.resolve(request, read_context) for request in requests)


__all__ = ["GeographyResolver"]
