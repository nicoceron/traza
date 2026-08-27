"""Quality execution, anomaly review, and promotion gating."""

from __future__ import annotations

import base64
from collections.abc import Callable, MutableMapping, Sequence
from datetime import datetime
from typing import Any

from cpdi_contracts import (
    Conflict,
    CursorPage,
    CursorPageRequest,
    HashRef,
    LakeSnapshotRef,
    MutationContext,
    PromotionDecision,
    PromotionTarget,
    QualityAnomaly,
    QualityAnomalyFilters,
    QualityEvaluationContext,
    QualityResult,
    QualityRunRequest,
    QualityRunResult,
    ReadContext,
    ReviewAnomalyRequest,
    ReviewDecision,
    RunContext,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_quality.rules import QualityRuleRegistry

type SnapshotResolver = Callable[[QualityRunRequest], LakeSnapshotRef]
type QualityResultSink = Callable[[QualityResult], QualityResult]


class QualityRunner:
    def __init__(
        self,
        registry: QualityRuleRegistry,
        snapshot_resolver: SnapshotResolver,
        now: Callable[[], datetime],
        *,
        result_sink: QualityResultSink | None = None,
        anomaly_sink: Callable[[Sequence[QualityResult]], None] | None = None,
    ) -> None:
        self.registry = registry
        self._snapshot_resolver = snapshot_resolver
        self._now = now
        self._result_sink = result_sink
        self._anomaly_sink = anomaly_sink

    def run(self, request: QualityRunRequest, context: RunContext) -> QualityRunResult:
        snapshot = self._snapshot_resolver(request)
        evaluation = QualityEvaluationContext(
            target_id=request.target_id,
            table_contract_id=request.table_contract_id,
            source_revision_ids=request.source_revision_ids,
            lake_snapshot=snapshot,
            pipeline_run_id=context.pipeline_run_id,
        )
        rules = (
            tuple(self.registry.get(rule_id) for rule_id in request.rule_ids)
            if request.rule_ids
            else self.registry.for_table(str(request.table_contract_id))
        )
        results: list[QualityResult] = []
        for rule in rules:
            try:
                result = rule.evaluate(evaluation)
            except Exception as error:
                seed = {
                    "pipeline": str(context.pipeline_run_id),
                    "rule": rule.spec.rule_id,
                    "target": request.target_id,
                    "version": rule.spec.version,
                }
                result = QualityResult(
                    quality_result_id=f"quality-{canonical_json_hash(seed)[:40]}",
                    rule_id=rule.spec.rule_id,
                    rule_version=rule.spec.version,
                    target_id=request.target_id,
                    source_revision_ids=request.source_revision_ids,
                    status="error",
                    severity=rule.spec.severity,
                    affected_rows=None,
                    observed={"safe_error_code": type(error).__name__.upper()},
                    expected=None,
                    sample_evidence=[],
                    pipeline_run_id=context.pipeline_run_id,
                )
            if self._result_sink is not None and not context.dry_run:
                result = self._result_sink(result)
            results.append(result)
        if self._anomaly_sink is not None and not context.dry_run:
            self._anomaly_sink(results)
        return QualityRunResult(
            target_id=request.target_id,
            results=results,
            passed=sum(item.status == "pass" for item in results),
            failed=sum(item.status == "fail" for item in results),
            errors=sum(item.status == "error" for item in results),
            completed_at=self._now(),
        )


class QualityReviewService:
    """Append-only review decisions over a mutable current-anomaly projection."""

    def __init__(self, now: Callable[[], datetime]) -> None:
        self._now = now
        self._anomalies: dict[str, QualityAnomaly] = {}
        self._reviews: list[ReviewDecision] = []
        self._idempotency: dict[str, tuple[str, ReviewDecision]] = {}

    def observe_results(self, results: Sequence[QualityResult]) -> None:
        now = self._now()
        for result in results:
            if result.status not in {"fail", "error"}:
                continue
            anomaly_id = f"anomaly-{result.quality_result_id}"
            prior = self._anomalies.get(anomaly_id)
            if prior is None:
                self._anomalies[anomaly_id] = QualityAnomaly(
                    anomaly_id=anomaly_id,
                    target_type="quality_target",
                    target_id=result.target_id,
                    anomaly_type=result.rule_id,
                    severity=result.severity,
                    status="open",
                    summary=f"Quality rule {result.rule_id} returned {result.status}.",
                    rule_id=result.rule_id,
                    rule_version=result.rule_version,
                    evidence=result.sample_evidence,
                    first_seen_at=now,
                    last_seen_at=now,
                )
            else:
                self._anomalies[anomaly_id] = prior.model_copy(update={"last_seen_at": now})

    @staticmethod
    def _scope(filters: QualityAnomalyFilters) -> str:
        return canonical_json_hash(filters)[:16]

    @classmethod
    def _cursor(cls, offset: int, filters: QualityAnomalyFilters) -> str:
        payload = {"offset": offset, "scope": cls._scope(filters)}
        body = canonical_json_dumps(payload)
        envelope = canonical_json_dumps({"body": body, "digest": canonical_json_hash(payload)[:16]})
        return base64.urlsafe_b64encode(envelope.encode()).decode().rstrip("=")

    @classmethod
    def _offset(cls, cursor: str | None, filters: QualityAnomalyFilters) -> int:
        if cursor is None:
            return 0
        try:
            padded = cursor + "=" * (-len(cursor) % 4)
            import json

            envelope = json.loads(base64.urlsafe_b64decode(padded).decode())
            payload = json.loads(envelope["body"])
            valid = envelope["digest"] == canonical_json_hash(payload)[:16]
            if not valid or payload["scope"] != cls._scope(filters):
                raise ValueError
            return int(payload["offset"])
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("invalid quality cursor") from error

    def list_anomalies(
        self,
        filters: QualityAnomalyFilters,
        page: CursorPageRequest,
        context: ReadContext,
    ) -> CursorPage[QualityAnomaly]:
        del context
        items = sorted(self._anomalies.values(), key=lambda item: item.anomaly_id)
        if filters.statuses:
            items = [item for item in items if item.status in filters.statuses]
        if filters.severities:
            items = [item for item in items if item.severity in filters.severities]
        if filters.anomaly_types:
            items = [item for item in items if item.anomaly_type in filters.anomaly_types]
        if filters.target_types:
            items = [item for item in items if item.target_type in filters.target_types]
        if filters.target_id:
            items = [item for item in items if item.target_id == filters.target_id]
        offset = self._offset(page.cursor, filters)
        selected = items[offset : offset + page.limit]
        next_offset = offset + len(selected)
        return CursorPage(
            items=selected,
            next_cursor=(self._cursor(next_offset, filters) if next_offset < len(items) else None),
        )

    def review_anomaly(
        self,
        anomaly_id: str,
        request: ReviewAnomalyRequest,
        context: MutationContext,
    ) -> ReviewDecision:
        anomaly = self._anomalies.get(anomaly_id)
        if anomaly is None:
            raise KeyError(anomaly_id)
        fingerprint = canonical_json_hash(
            {"anomaly": anomaly_id, "request": request.model_dump(mode="json")}
        )
        existing = self._idempotency.get(context.idempotency_key)
        if existing is not None:
            if existing[0] != fingerprint:
                raise Conflict(
                    "Anomaly review idempotency key contains different content.",
                    code="ANOMALY_REVIEW_IDEMPOTENCY_CONFLICT",
                )
            return existing[1]
        prior = next(
            (item for item in reversed(self._reviews) if item.target_id == anomaly_id), None
        )
        mapped = {
            "accept": "approve",
            "resolve": "approve",
            "reject": "reject",
            "needs_more_evidence": "needs_more_evidence",
        }[request.decision]
        decision_hash = canonical_json_hash({"key": context.idempotency_key})[:40]
        decision = ReviewDecision(
            review_decision_id=f"review-{decision_hash}",
            target_type="anomaly",
            target_id=anomaly_id,
            decision=mapped,
            reason=request.reason,
            reviewer_id=context.principal_id,
            evidence=request.evidence,
            supersedes_decision_id=prior.review_decision_id if prior else None,
            created_at=self._now(),
        )
        status = {
            "accept": "accepted",
            "resolve": "resolved",
            "reject": "rejected",
            "needs_more_evidence": "under_review",
        }[request.decision]
        self._reviews.append(decision)
        self._anomalies[anomaly_id] = anomaly.model_copy(
            update={"status": status, "last_seen_at": decision.created_at}
        )
        self._idempotency[context.idempotency_key] = (fingerprint, decision)
        return decision

    def is_exception(self, result: QualityResult) -> bool:
        anomaly = self._anomalies.get(f"anomaly-{result.quality_result_id}")
        return anomaly is not None and anomaly.status == "accepted"

    def decisions(self, anomaly_id: str | None = None) -> tuple[ReviewDecision, ...]:
        return tuple(
            item for item in self._reviews if anomaly_id is None or item.target_id == anomaly_id
        )


class PromotionGate:
    """Keep current projections unchanged whenever a non-exempt blocking rule fails."""

    def __init__(
        self,
        registry: QualityRuleRegistry,
        exception_resolver: Callable[[QualityResult], bool] | None = None,
    ) -> None:
        self.registry = registry
        self._exception_resolver = exception_resolver or (lambda _result: False)

    def evaluate(
        self, target: PromotionTarget, results: Sequence[QualityResult]
    ) -> PromotionDecision:
        del target
        blocking: list[Any] = []
        warnings: list[Any] = []
        for result in results:
            if result.status not in {"fail", "error"}:
                continue
            mode = self.registry.get(result.rule_id, result.rule_version).spec.mode
            if mode == "block" and not self._exception_resolver(result):
                blocking.append(result.quality_result_id)
            elif mode in {"block", "warn"}:
                warnings.append(result.quality_result_id)
        decision = "block" if blocking else ("allow_with_warnings" if warnings else "allow")
        return PromotionDecision(
            decision=decision,
            blocking_result_ids=blocking,
            warning_result_ids=warnings,
            rule_set_hash=HashRef(hex_digest=self.registry.registry_hash()),
        )

    def apply(
        self,
        target: PromotionTarget,
        results: Sequence[QualityResult],
        current_versions: MutableMapping[str, str],
    ) -> PromotionDecision:
        decision = self.evaluate(target, results)
        if decision.decision != "block":
            current_versions[target.target_id] = target.candidate_version
        return decision


__all__ = [
    "PromotionGate",
    "QualityResultSink",
    "QualityReviewService",
    "QualityRunner",
    "SnapshotResolver",
]
