"""Explainable review priority and a rebuildable, version-bound queue projection."""

from datetime import UTC, date, datetime, time, timedelta
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.policy import DEFAULT_PRIORITY_RULE, PriorityRule
from cpdi_contracts.workflow_policy import pinned_policy, rule_observation
from cpdi_contracts.workflows import WorkRevision

# Each case is ranked by the rule of its pinned published policy (the default rule
# without one) into tiers 0-2; ties use the newest retained revision, then case ID.
QUEUE_ORDERING = "case_policy_priority_tier_then_newest_revision_then_case_id/1"
Kind = Literal["opportunity", "shortlist", "relationship", "market"]
ReviewState = Literal[
    "pending", "needs_information", "conditionally_approved", "approved", "declined", "expired"
]


class QueueModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class EvidenceWindow(QueueModel):
    check_id: str
    missing: bool
    observed_from: AwareDatetime | None
    valid_until: AwareDatetime | None


class AssignedTask(QueueModel):
    task_id: str
    title: str
    owner: str
    due_date: date | None


class QueueProjection(QueueModel):
    schema_version: Literal["review-queue/1"] = "review-queue/1"
    tenant_id: str
    case_id: str
    revision: int
    work_sha256: str
    kind: Kind
    title: str
    owner: str
    review_state: ReviewState
    updated_at: AwareDatetime
    decision_expires_on: date | None
    candidate_findings: int
    identity_reviews_pending: int
    windows: list[EvidenceWindow]
    tasks: list[AssignedTask]
    # Absent means the default rule: every projection retained before selectable
    # rules keeps its exact hash, and only a pinned non-default rule is recorded.
    priority_rule: PriorityRule | None = Field(default=None, exclude_if=lambda value: value is None)
    sha256: str

    @model_validator(mode="after")
    def integrity(self):
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("QUEUE_PROJECTION_INTEGRITY")
        return self


def project_review(work: WorkRevision) -> QueueProjection:
    """Project evidence availability, separate from identity and the human decision."""
    policy = pinned_policy(work.evidence)
    rules = (
        {rule.check_id: rule for rule in policy.content.checks if rule.requirement == "required"}
        if policy
        else {}
    )
    checks = {check.check_id: check for check in work.content.checks}
    observations = {item.evidence_id: item for item in work.evidence}
    windows = []
    if work.kind == "relationship" and policy is None:
        windows.append(
            EvidenceWindow(
                check_id="published-policy-required",
                missing=True,
                observed_from=None,
                valid_until=None,
            )
        )
    required = set(rules) | {check.check_id for check in checks.values() if check.required}
    for check_id in sorted(required):
        check, rule = checks.get(check_id), rules.get(check_id)
        values = (
            [observations[key] for key in check.evidence_ids if key in observations]
            if check
            else []
        )
        if rule:
            values = [value for value in values if rule_observation(rule, value)]
        missing = (
            not check
            or check.execution != "succeeded"
            or check.outcome in {"not_checked", "unavailable"}
            or not values
            or any(not value.complete for value in values)
        )
        starts = [value.observed_at for value in values]
        ends = (
            [value.observed_at + timedelta(hours=rule.freshness_hours) for value in values]
            if rule
            else []
        )
        if check and check.valid_until:
            ends.append(
                datetime.max.replace(tzinfo=UTC)
                if check.valid_until == date.max
                else datetime.combine(check.valid_until + timedelta(days=1), time.min, UTC)
            )
        if check and check.outcome == "stale" and starts:
            ends.append(max(starts))
        # A matched private-list entry or the list's retention bounds its own evidence.
        ends.extend(
            datetime.fromisoformat(value.payload["valid_until"])
            for value in values
            if value.kind == "private_list" and value.payload.get("valid_until")
        )
        if not ends:
            missing = True
        windows.append(
            EvidenceWindow(
                check_id=check_id,
                missing=bool(missing),
                observed_from=max(starts) if starts else None,
                valid_until=min(ends) if ends else None,
            )
        )
    rule = policy.content.priority_rule if policy else DEFAULT_PRIORITY_RULE
    raw = dict(
        schema_version="review-queue/1",
        tenant_id=work.tenant_id,
        case_id=work.case_id,
        revision=work.revision,
        work_sha256=work.sha256,
        kind=work.kind,
        title=work.title,
        owner=work.content.owner,
        review_state=work.content.decision.disposition,
        updated_at=work.updated_at.isoformat().replace("+00:00", "Z"),
        decision_expires_on=work.content.decision.expires_on.isoformat()
        if work.content.decision.expires_on
        else None,
        candidate_findings=sum(
            check.outcome == "candidate_finding"
            and check.review not in {"accepted", "rejected_match"}
            for check in checks.values()
        ),
        identity_reviews_pending=sum(
            check.identity in {"unresolved", "disputed"} for check in checks.values()
        ),
        windows=[window.model_dump(mode="json") for window in windows],
        tasks=[
            AssignedTask(
                task_id=task.task_id, title=task.title, owner=task.owner, due_date=task.due_date
            ).model_dump(mode="json")
            for task in work.content.tasks
            if task.status == "open"
        ],
        **({} if rule == DEFAULT_PRIORITY_RULE else {"priority_rule": rule}),
    )
    return QueueProjection(**raw, sha256=canonical_json_hash(raw))


class QueueFilters(QueueModel):
    query: str = Field(default="", max_length=120)
    kind: Kind | Literal[""] = ""
    assignment: Literal["all", "mine", "owned", "assigned"] = "mine"
    owner: str = Field(default="", max_length=160, pattern=r"^[A-Za-z0-9._:-]*$")
    review_state: ReviewState | Literal[""] = ""
    overdue: bool = False
    freshness: Literal["all", "missing", "stale", "current"] = "all"
    acknowledged: Literal["all", "hide", "only"] = "hide"


class QueueItem(QueueModel):
    tenant_id: str
    case_id: str
    revision: int
    work_sha256: str
    kind: Kind
    title: str
    owner: str
    review_state: ReviewState
    updated_at: AwareDatetime
    priority: Literal["mandatory_evidence", "candidate_findings", "routine"]
    priority_rule: PriorityRule
    priority_tier: int = Field(ge=0, le=2)
    missing_required: int
    stale_required: int
    candidate_findings: int
    identity_reviews_pending: int
    overdue_tasks: int
    decision_expired: bool
    tasks: list[AssignedTask]
    assigned_to_me: bool
    acknowledged: bool
    attention_sha256: str


class QueuePage(QueueModel):
    items: list[QueueItem]
    next_cursor: str | None
    as_of: AwareDatetime
    projection_watermark: int
    ordering: Literal["case_policy_priority_tier_then_newest_revision_then_case_id/1"] = (
        QUEUE_ORDERING
    )
    default_priority_rule: PriorityRule = DEFAULT_PRIORITY_RULE


class AcknowledgeReview(QueueModel):
    expected_revision: int = Field(ge=1)
    work_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    attention_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    reason: str = Field(min_length=10, max_length=1000)


class ReviewAcknowledgement(QueueModel):
    tenant_id: str
    case_id: str
    revision: int
    work_sha256: str
    attention_sha256: str
    principal_id: str
    acknowledged_at: AwareDatetime
    reason: str


class QueueBackfillResult(QueueModel):
    processed: int = Field(ge=0, le=100)
    remaining: bool
