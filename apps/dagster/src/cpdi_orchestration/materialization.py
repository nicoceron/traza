"""Released, demand-aware materialization policy for P21.

The controller is deliberately small.  Source HTTP remains owned by P07 and
query execution remains owned by P06; P21 only decides whether a planned
snapshot should fetch, reuse an immutable revision, or wait for an explicit
data-bearing request.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from cpdi_contracts import ContractViolation, SnapshotPlan, SourceRevisionSummary

MaterializationStrategy = Literal["catalog_only", "cache_on_demand", "scheduled_materialization"]
MaterializationAction = Literal["fetch", "reuse", "defer"]
ExecutionIntent = Literal["scheduled_refresh", "preview", "analysis", "report", "force_refresh"]

_STRATEGIES = frozenset({"catalog_only", "cache_on_demand", "scheduled_materialization"})
_INTENTS = frozenset({"scheduled_refresh", "preview", "analysis", "report", "force_refresh"})
_DATA_ROLES = frozenset({"data", "document", "geometry"})


@dataclass(frozen=True, slots=True)
class MaterializationPolicy:
    """Validated policy attached to one released portfolio record."""

    portfolio_id: str
    source_system_id: str
    strategy: MaterializationStrategy
    freshness_ttl_seconds: int
    stale_if_error_seconds: int
    promotion_review_after_requests: int | None
    scratch_retention_seconds: int
    retain_raw_evidence: bool

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> MaterializationPolicy:
        portfolio_id = record.get("portfolio_id")
        source_system_id = record.get("source_system_id")
        value = record.get("execution_policy")
        if not isinstance(portfolio_id, str) or not portfolio_id:
            raise ValueError("portfolio_id is required for an execution policy")
        if not isinstance(source_system_id, str) or not source_system_id:
            raise ValueError("source_system_id is required for an execution policy")
        if not isinstance(value, Mapping):
            raise ValueError(f"{portfolio_id} has no execution_policy")

        strategy = value.get("strategy")
        freshness = value.get("freshness_ttl_seconds")
        stale = value.get("stale_if_error_seconds")
        promotion = value.get("promotion_review_after_requests")
        scratch = value.get("scratch_retention_seconds")
        retain_raw = value.get("retain_raw_evidence")

        if strategy not in _STRATEGIES:
            raise ValueError(f"{portfolio_id} has an invalid materialization strategy")
        for field, item in (
            ("freshness_ttl_seconds", freshness),
            ("stale_if_error_seconds", stale),
            ("scratch_retention_seconds", scratch),
        ):
            if not isinstance(item, int) or isinstance(item, bool) or item < 0:
                raise ValueError(f"{portfolio_id} has an invalid {field}")
        if stale < freshness:
            raise ValueError(f"{portfolio_id} stale allowance is shorter than its freshness TTL")
        if promotion is not None and (
            not isinstance(promotion, int)
            or isinstance(promotion, bool)
            or not 2 <= promotion <= 100
        ):
            raise ValueError(f"{portfolio_id} has an invalid promotion review threshold")
        if strategy != "cache_on_demand" and promotion is not None:
            raise ValueError(f"{portfolio_id} may not auto-review a non-demand cache")
        if scratch != 0:
            raise ValueError(f"{portfolio_id} scratch data must be disposable")
        if retain_raw is not True:
            raise ValueError(f"{portfolio_id} must retain fetched raw evidence")

        return cls(
            portfolio_id=portfolio_id,
            source_system_id=source_system_id,
            strategy=strategy,
            freshness_ttl_seconds=freshness,
            stale_if_error_seconds=stale,
            promotion_review_after_requests=promotion,
            scratch_retention_seconds=scratch,
            retain_raw_evidence=retain_raw,
        )


@dataclass(frozen=True, slots=True)
class MaterializationDecision:
    """One safe, telemetry-ready decision for a precomputed snapshot plan."""

    action: MaterializationAction
    reason_code: str
    intent: ExecutionIntent
    data_bearing: bool
    revision_age_seconds: int | None
    policy: MaterializationPolicy

    def event_payload(self) -> dict[str, Any]:
        return {
            "portfolio_id": self.policy.portfolio_id,
            "source_system_id": self.policy.source_system_id,
            "strategy": self.policy.strategy,
            "action": self.action,
            "reason_code": self.reason_code,
            "execution_intent": self.intent,
            "data_bearing": self.data_bearing,
            "revision_age_seconds": self.revision_age_seconds,
            "freshness_ttl_seconds": self.policy.freshness_ttl_seconds,
            "stale_if_error_seconds": self.policy.stale_if_error_seconds,
            "scratch_retention_seconds": self.policy.scratch_retention_seconds,
            "retain_raw_evidence": self.policy.retain_raw_evidence,
        }


def execution_intent(request: object) -> ExecutionIntent:
    """Read only the controller-owned intent from an orchestration request."""

    raw = (
        request.get("execution_intent", "scheduled_refresh")
        if isinstance(request, Mapping)
        else "scheduled_refresh"
    )
    aliases = {"refresh": "force_refresh", "scheduled": "scheduled_refresh"}
    normalized = aliases.get(str(raw).casefold().strip(), str(raw).casefold().strip())
    if normalized not in _INTENTS:
        raise ContractViolation(
            "The materialization execution intent is invalid.",
            code="MATERIALIZATION_INTENT_INVALID",
        )
    return normalized  # type: ignore[return-value]


def revision_age_seconds(revision: SourceRevisionSummary | None, now: datetime) -> int | None:
    if revision is None:
        return None
    observed = revision.retrieved_at
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=UTC)
    current = now if now.tzinfo is not None else now.replace(tzinfo=UTC)
    return max(0, int((current.astimezone(UTC) - observed.astimezone(UTC)).total_seconds()))


def plan_is_data_bearing(plan: SnapshotPlan) -> bool:
    return plan.mode != "metadata_only" or any(part.role in _DATA_ROLES for part in plan.parts)


class MaterializationController:
    """Choose fetch/reuse/defer without performing I/O or deleting evidence."""

    def decide(
        self,
        *,
        policy: MaterializationPolicy,
        plan: SnapshotPlan,
        previous: SourceRevisionSummary | None,
        request: object,
        now: datetime,
    ) -> MaterializationDecision:
        intent = execution_intent(request)
        data_bearing = plan_is_data_bearing(plan)
        age = revision_age_seconds(previous, now)

        if policy.strategy == "catalog_only" and data_bearing:
            return MaterializationDecision(
                action="defer",
                reason_code="CATALOG_ONLY_DATA_BLOCKED",
                intent=intent,
                data_bearing=True,
                revision_age_seconds=age,
                policy=policy,
            )

        if intent != "force_refresh" and age is not None and age < policy.freshness_ttl_seconds:
            return MaterializationDecision(
                action="reuse",
                reason_code="FRESH_REVISION_REUSED",
                intent=intent,
                data_bearing=data_bearing,
                revision_age_seconds=age,
                policy=policy,
            )

        if policy.strategy == "cache_on_demand" and data_bearing and intent == "scheduled_refresh":
            return MaterializationDecision(
                action="defer",
                reason_code="ON_DEMAND_DATA_NOT_REQUESTED",
                intent=intent,
                data_bearing=True,
                revision_age_seconds=age,
                policy=policy,
            )

        if intent == "force_refresh":
            reason = "FORCE_REFRESH_REQUESTED"
        elif previous is None:
            reason = "REVISION_MISSING"
        elif data_bearing:
            reason = "DATA_REVISION_STALE"
        else:
            reason = "METADATA_REVISION_STALE"
        return MaterializationDecision(
            action="fetch",
            reason_code=reason,
            intent=intent,
            data_bearing=data_bearing,
            revision_age_seconds=age,
            policy=policy,
        )

    @staticmethod
    def permits_stale_fallback(
        policy: MaterializationPolicy,
        previous: SourceRevisionSummary | None,
        now: datetime,
    ) -> bool:
        age = revision_age_seconds(previous, now)
        return age is not None and age <= policy.stale_if_error_seconds


__all__ = [
    "MaterializationController",
    "MaterializationDecision",
    "MaterializationPolicy",
    "execution_intent",
    "plan_is_data_bearing",
    "revision_age_seconds",
]
