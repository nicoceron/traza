"""Append-only assertion, proposal, review, and preferred-selection services."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any, ClassVar

from pydantic import BaseModel

from cpdi_contracts import (
    AssetAssertion,
    AssetAssertionCandidate,
    Conflict,
    EvidenceRef,
    MutationContext,
    PreferredAssertionResult,
    ProposedAssertion,
    ReviewAssertionRequest,
    ReviewDecision,
    RunContext,
    SourceInterpretation,
    canonical_json_hash,
)


def _jsonable(value: object) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [_jsonable(item) for item in value]
    return value


def _stable_id(prefix: str, value: object) -> str:
    return f"{prefix}-{canonical_json_hash(_jsonable(value))[:40]}"


class AssertionService:
    """In-process domain ledger; persistence is supplied by the P04 composition adapter."""

    def __init__(self, now: Callable[[], datetime]) -> None:
        self._now = now
        self._assertions: list[AssetAssertion] = []
        self._reviews: list[ReviewDecision] = []
        self._idempotency: dict[str, tuple[str, Any]] = {}

    def _append(
        self,
        *,
        asset_id: str,
        source_revision_id: str | None,
        candidate: AssetAssertionCandidate,
        assertion_type: str | None = None,
        seed: object,
    ) -> AssetAssertion:
        assertion_id = _stable_id("assertion", seed)
        existing = next(
            (item for item in self._assertions if item.assertion_id == assertion_id), None
        )
        if existing is not None:
            return existing
        assertion = AssetAssertion(
            assertion_id=assertion_id,
            asset_id=asset_id,
            source_revision_id=source_revision_id,
            field_path=candidate.field_path,
            value=candidate.value,
            assertion_type=assertion_type or candidate.assertion_type,
            confidence=candidate.confidence,
            status="active",
            evidence=list(candidate.evidence),
            created_at=self._now(),
        )
        self._assertions.append(assertion)
        return assertion

    def append_source_assertions(
        self, interpretation: SourceInterpretation, context: RunContext
    ) -> tuple[AssetAssertion, ...]:
        created = []
        for ordinal, candidate in enumerate(interpretation.assertions):
            if candidate.assertion_type != "SOURCE":
                continue
            created.append(
                self._append(
                    asset_id=str(interpretation.asset_id),
                    source_revision_id=str(interpretation.revision_id),
                    candidate=candidate,
                    seed={
                        "asset": str(interpretation.asset_id),
                        "candidate": candidate,
                        "ordinal": ordinal,
                        "revision": str(interpretation.revision_id),
                    },
                )
            )
        return tuple(created)

    def append_derived(
        self,
        asset_id: str,
        source_revision_id: str | None,
        candidate: AssetAssertionCandidate,
        context: RunContext,
    ) -> AssetAssertion:
        if candidate.assertion_type != "DERIVED":
            raise ValueError("derived assertion candidate must have type DERIVED")
        return self._append(
            asset_id=asset_id,
            source_revision_id=source_revision_id,
            candidate=candidate,
            seed={"candidate": candidate, "idempotency": context.idempotency_key},
        )

    def propose(self, proposal: ProposedAssertion, context: MutationContext) -> AssetAssertion:
        fingerprint = canonical_json_hash(proposal)
        existing = self._idempotency.get(context.idempotency_key)
        if existing is not None:
            if existing[0] != fingerprint:
                raise Conflict(
                    "Assertion idempotency key contains different content.",
                    code="ASSERTION_IDEMPOTENCY_CONFLICT",
                )
            return existing[1]
        candidate = AssetAssertionCandidate(
            field_path=proposal.field_path,
            value=proposal.value,
            assertion_type="PROPOSED",
            confidence=proposal.confidence,
            evidence=proposal.evidence,
        )
        assertion = self._append(
            asset_id=str(proposal.asset_id),
            source_revision_id=None,
            candidate=candidate,
            seed={"idempotency": context.idempotency_key, "proposal": proposal},
        )
        self._idempotency[context.idempotency_key] = (fingerprint, assertion)
        return assertion

    def review(
        self,
        assertion_id: str,
        request: ReviewAssertionRequest,
        context: MutationContext,
    ) -> ReviewDecision:
        target = next(
            (item for item in self._assertions if item.assertion_id == assertion_id), None
        )
        if target is None:
            raise KeyError(assertion_id)
        fingerprint = canonical_json_hash(
            {"assertion_id": assertion_id, "request": request.model_dump(mode="json")}
        )
        existing = self._idempotency.get(context.idempotency_key)
        if existing is not None:
            if existing[0] != fingerprint:
                raise Conflict(
                    "Review idempotency key contains different content.",
                    code="REVIEW_IDEMPOTENCY_CONFLICT",
                )
            return existing[1]
        prior = next(
            (item for item in reversed(self._reviews) if item.target_id == assertion_id), None
        )
        decision = ReviewDecision(
            review_decision_id=_stable_id(
                "review",
                {"idempotency": context.idempotency_key, "target": assertion_id},
            ),
            target_type="assertion",
            target_id=assertion_id,
            decision=request.decision,
            reason=request.reason,
            reviewer_id=context.principal_id,
            evidence=request.evidence,
            supersedes_decision_id=prior.review_decision_id if prior else None,
            created_at=self._now(),
        )
        self._reviews.append(decision)
        if request.decision == "approve":
            review_evidence = EvidenceRef(
                evidence_id=decision.review_decision_id,
                evidence_type="review_decision",
                object_id=assertion_id,
                source_revision_id=target.source_revision_id,
                label="Human assertion review",
                access_class="PUBLIC",
                as_of=decision.created_at,
            )
            reviewed = AssetAssertionCandidate(
                field_path=target.field_path,
                value=target.value,
                assertion_type="PROPOSED",
                confidence=target.confidence,
                evidence=[*target.evidence, review_evidence],
            )
            self._append(
                asset_id=str(target.asset_id),
                source_revision_id=(
                    str(target.source_revision_id) if target.source_revision_id else None
                ),
                candidate=reviewed,
                assertion_type="REVIEWED",
                seed={"review_decision_id": decision.review_decision_id},
            )
        self._idempotency[context.idempotency_key] = (fingerprint, decision)
        return decision

    def list_assertions(
        self, asset_id: str, *, as_of: datetime | None = None
    ) -> tuple[AssetAssertion, ...]:
        return tuple(
            item
            for item in self._assertions
            if str(item.asset_id) == asset_id and (as_of is None or item.created_at <= as_of)
        )

    def list_reviews(self, target_id: str | None = None) -> tuple[ReviewDecision, ...]:
        return tuple(
            item for item in self._reviews if target_id is None or item.target_id == target_id
        )

    def rejected_assertion_ids(self) -> set[str]:
        latest: dict[str, ReviewDecision] = {}
        for review in self._reviews:
            latest[review.target_id] = review
        return {target_id for target_id, review in latest.items() if review.decision == "reject"}


class PreferredAssertionSelector:
    RULE_VERSION = "assertion-precedence-v1"
    _PRECEDENCE: ClassVar[dict[str, int]] = {
        "REVIEWED": 4,
        "SOURCE": 3,
        "DERIVED": 2,
        "PROPOSED": 1,
    }

    def __init__(self, assertions: AssertionService) -> None:
        self._assertions = assertions

    def select(
        self,
        asset_id: str,
        field_path: str,
        as_of: datetime | None = None,
    ) -> PreferredAssertionResult:
        rejected = self._assertions.rejected_assertion_ids()
        candidates = [
            item
            for item in self._assertions.list_assertions(asset_id, as_of=as_of)
            if item.field_path == field_path
            and item.status == "active"
            and item.assertion_id not in rejected
        ]
        ranked = sorted(
            candidates,
            key=lambda item: (
                -self._PRECEDENCE[item.assertion_type],
                -(item.confidence if item.confidence is not None else -1),
                -item.created_at.timestamp(),
                item.assertion_id,
            ),
        )
        selectable = [item for item in ranked if item.assertion_type != "PROPOSED"]
        selected = selectable[0] if selectable else None
        warnings: list[str] = []
        distinct = {canonical_json_hash(item.value) for item in candidates}
        if len(distinct) > 1:
            warnings.append("CONTRADICTORY_ACTIVE_ASSERTIONS")
        if selected:
            warnings.append(f"SELECTED_BY_PRECEDENCE:{selected.assertion_type}")
        elif candidates:
            warnings.append("PROPOSAL_REQUIRES_REVIEW")
        return PreferredAssertionResult(
            asset_id=asset_id,
            field_path=field_path,
            selected=selected,
            candidates=ranked,
            rule_version=self.RULE_VERSION,
            warnings=warnings,
        )


__all__ = ["AssertionService", "PreferredAssertionSelector"]
