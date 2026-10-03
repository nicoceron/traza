"""Versioned private work over source-resolved evidence. Additive to frozen R1."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.buyer_intent import BuyerCommercialContext
from cpdi_contracts.commercial_assessments import CommercialAssessment
from cpdi_contracts.relationship_assertions import RelationshipAssertion
from cpdi_contracts.renewal_reviews import RenewalReview
from cpdi_contracts.review_escalations import ReviewEscalation
from cpdi_contracts.scenarios import ScenarioRequest

Identifier = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
Text = Annotated[str, Field(min_length=1, max_length=1000)]
Note = Annotated[str, Field(max_length=4000)]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Kind = Literal["opportunity", "shortlist", "relationship", "market"]


class WorkModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class WorkScope(WorkModel):
    question: Text
    jurisdiction: Annotated[str, Field(min_length=2, max_length=100)] = "Colombia"
    relationship: Annotated[str, Field(max_length=300)] = ""
    activity: Annotated[str, Field(max_length=300)] = ""
    geography: Annotated[str, Field(min_length=1, max_length=300)]
    as_of: date
    offering_kind: Literal["goods", "service", "mixed"] = "goods"
    commercial_context: BuyerCommercialContext | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    specification: Annotated[str, Field(max_length=5000)] = ""
    policy_name: Annotated[str, Field(max_length=200)] = ""
    policy_version: Annotated[str, Field(max_length=256)] = ""


class WorkTask(WorkModel):
    task_id: Identifier
    title: Text
    owner: Identifier
    due_date: date | None = None
    status: Literal["open", "done", "cancelled"] = "open"
    receipt: Note = ""
    evidence_ids: Annotated[list[Identifier], Field(max_length=20)] = []
    escalation: ReviewEscalation | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def completion(self) -> Self:
        if self.status != "open" and not self.receipt:
            raise ValueError("TASK_COMPLETION_RECEIPT_REQUIRED")
        return self


class Qualification(WorkModel):
    status: Literal[
        "discovered",
        "triage",
        "qualified",
        "pursuing",
        "won",
        "lost",
        "closed",
        "needs_information",
        "not_relevant",
    ] = "discovered"
    fit_reasons: Note = ""
    exclusions: Note = ""
    missing_evidence: Note = ""
    rationale: Note = ""
    next_action: Annotated[str, Field(max_length=1000)] = ""
    due_date: date | None = None
    win_receipt: Note = ""

    @model_validator(mode="after")
    def transition_evidence(self) -> Self:
        if self.status != "discovered" and not self.rationale:
            raise ValueError("QUALIFICATION_RATIONALE_REQUIRED")
        if self.status in {"qualified", "pursuing"} and (
            not self.fit_reasons or not self.next_action
        ):
            raise ValueError("QUALIFICATION_FIT_AND_ACTION_REQUIRED")
        if self.status == "won" and not self.win_receipt:
            raise ValueError("CUSTOMER_WIN_RECEIPT_REQUIRED")
        return self


class SupplierQuote(WorkModel):
    origin: Literal["customer_record"] = "customer_record"
    receipt: Text
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    quantity: Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=6)]
    unit: Annotated[str, Field(min_length=1, max_length=80)]
    total: Annotated[Decimal, Field(ge=0, max_digits=20, decimal_places=6)]
    tax_basis: Annotated[str, Field(min_length=1, max_length=200)]
    delivery_basis: Annotated[str, Field(min_length=1, max_length=300)]
    incoterm: Annotated[str, Field(min_length=1, max_length=80)]
    quoted_on: date
    valid_until: date

    @model_validator(mode="after")
    def dates(self) -> Self:
        if self.valid_until < self.quoted_on:
            raise ValueError("QUOTE_VALIDITY_INVALID")
        return self


class SupplierAssessment(WorkModel):
    evidence_id: Identifier
    identity: Literal["source_observation", "unresolved", "corroborated", "disputed"] = (
        "source_observation"
    )
    identity_receipt: Note = ""
    capability: Note = ""
    capability_receipt: Note = ""
    operating_site: Annotated[str, Field(max_length=500)] = ""
    certificate_holder: Annotated[str, Field(max_length=300)] = ""
    certificate_scope: Annotated[str, Field(max_length=1000)] = ""
    certificate_expiry: date | None = None
    certificate_receipt: Note = ""
    delivery_evidence: Note = ""
    unknowns: Note = ""
    quote: SupplierQuote | None = None

    @model_validator(mode="after")
    def supported(self) -> Self:
        if self.identity == "corroborated" and not self.identity_receipt:
            raise ValueError("IDENTITY_CORROBORATION_RECEIPT_REQUIRED")
        if self.capability and not self.capability_receipt:
            raise ValueError("CAPABILITY_RECEIPT_REQUIRED")
        if self.certificate_scope and not all(
            (self.certificate_holder, self.certificate_expiry, self.certificate_receipt)
        ):
            raise ValueError("CERTIFICATE_SCOPE_RECEIPT_REQUIRED")
        return self


class Shortlist(WorkModel):
    status: Literal["draft", "evidence_requested", "comparable", "selected", "closed"] = "draft"
    candidates: Annotated[list[SupplierAssessment], Field(max_length=10)] = []
    selected_id: Identifier | None = None
    rationale: Note = ""

    @model_validator(mode="after")
    def selected(self) -> Self:
        ids = [c.evidence_id for c in self.candidates]
        if len(ids) != len(set(ids)):
            raise ValueError("SHORTLIST_DUPLICATE")
        if self.selected_id is not None and self.selected_id not in ids:
            raise ValueError("SHORTLIST_SELECTION_INVALID")
        if self.status == "selected" and (not self.selected_id or not self.rationale):
            raise ValueError("SHORTLIST_SELECTION_REASON_REQUIRED")
        if self.status == "closed" and not self.rationale:
            raise ValueError("SHORTLIST_CLOSURE_REASON_REQUIRED")
        return self


class ReviewCheck(WorkModel):
    check_id: Identifier
    label: Text
    required: bool = True
    execution: Literal[
        "not_requested", "queued", "running", "succeeded", "partial", "failed", "cancelled"
    ] = "not_requested"
    identity: Literal["source_observation", "unresolved", "corroborated", "disputed"] = "unresolved"
    outcome: Literal[
        "not_checked",
        "no_match_within_scope",
        "candidate_finding",
        "unavailable",
        "stale",
        "not_applicable",
    ] = "not_checked"
    provenance: Literal[
        "official_publication", "counterparty_declaration", "customer_record", "licensed_provider"
    ] = "customer_record"
    processing: Literal[
        "original_observation", "extracted_value", "deterministic_calculation", "analyst_inference"
    ] = "analyst_inference"
    review: Literal[
        "unreviewed", "accepted", "rejected_match", "escalated", "needs_information"
    ] = "unreviewed"
    evidence_ids: Annotated[list[Identifier], Field(max_length=20)] = []
    receipt: Note = ""
    rationale: Note = ""
    valid_until: date | None = None

    @model_validator(mode="after")
    def evidence(self) -> Self:
        if self.review in {"accepted", "rejected_match"} and (
            not self.receipt or not self.rationale
        ):
            raise ValueError("CHECK_REVIEW_RECEIPT_REQUIRED")
        if self.outcome == "no_match_within_scope" and (
            self.execution != "succeeded" or not self.evidence_ids
        ):
            raise ValueError("NO_MATCH_REQUIRES_SUCCESSFUL_EVIDENCE")
        if self.provenance == "official_publication" and not self.evidence_ids:
            raise ValueError("OFFICIAL_PROVENANCE_REQUIRES_SOURCE_EVIDENCE")
        return self


class DecisionAlternative(WorkModel):
    """One option the decision maker considered and did not choose."""

    option: Annotated[str, Field(min_length=1, max_length=300)]
    rationale: Text
    rejected_reason: Text


class WorkDecision(WorkModel):
    disposition: Literal[
        "pending", "needs_information", "conditionally_approved", "approved", "declined", "expired"
    ] = "pending"
    rationale: Note = ""
    # Revisions saved before structured alternatives keep their free text verbatim:
    # their hashes cover that exact value. The workflow writer accepts text only when
    # it is carried forward unchanged; new and changed decisions record a bounded list.
    alternatives: Annotated[list[DecisionAlternative], Field(max_length=10)] | Note = []
    conditions: Note = ""
    expires_on: date | None = None

    @model_validator(mode="after")
    def accountability(self) -> Self:
        if self.disposition != "pending" and not self.rationale:
            raise ValueError("DECISION_RATIONALE_REQUIRED")
        if self.disposition == "conditionally_approved" and (
            not self.conditions or not self.expires_on
        ):
            raise ValueError("CONDITIONAL_APPROVAL_EXPIRY_REQUIRED")
        if isinstance(self.alternatives, list):
            options = [item.option.casefold() for item in self.alternatives]
            if len(options) != len(set(options)):
                raise ValueError("DECISION_ALTERNATIVE_DUPLICATE")
        return self


def decision_lapsed(decision: WorkDecision, today: date) -> bool:
    """An approval with a stated validity lapses on its UTC expiry day."""
    return (
        decision.disposition in {"approved", "conditionally_approved"}
        and decision.expires_on is not None
        and decision.expires_on <= today
    )


class WorkContent(WorkModel):
    relationship_assertions: Annotated[
        list[RelationshipAssertion], Field(max_length=20, exclude_if=lambda value: not value)
    ] = []
    renewal_reviews: Annotated[
        list[RenewalReview], Field(max_length=10, exclude_if=lambda value: not value)
    ] = []
    commercial_assessments: Annotated[
        list[CommercialAssessment], Field(max_length=20, exclude_if=lambda value: not value)
    ] = []
    owner: Identifier
    scope: WorkScope
    qualification: Qualification | None = None
    shortlist: Shortlist | None = None
    checks: Annotated[list[ReviewCheck], Field(max_length=40)] = []
    decision: WorkDecision = WorkDecision()
    tasks: Annotated[list[WorkTask], Field(max_length=100)] = []
    tags: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=80)]], Field(max_length=20)
    ] = []
    note: Note = ""

    @model_validator(mode="after")
    def unique_ids(self) -> Self:
        renewal_keys = [
            (
                item.preview.request.selection.evidence_id,
                item.preview.request.selection.observation_id,
            )
            for item in self.renewal_reviews
        ]
        if len(renewal_keys) != len(set(renewal_keys)):
            raise ValueError("WORK_ITEM_DUPLICATE")
        for items, field in (
            (self.tasks, "task_id"),
            (self.checks, "check_id"),
            (self.commercial_assessments, "assessment_id"),
            (self.relationship_assertions, "assertion_id"),
        ):
            ids = [getattr(item, field) for item in items]
            if len(set(ids)) != len(ids):
                raise ValueError("WORK_ITEM_DUPLICATE")
        return self


class WorkEvidence(WorkModel):
    evidence_id: Identifier
    kind: Literal[
        "procurement",
        "directory",
        "screening",
        "market",
        "survey",
        "scenario",
        "policy",
        "private_list",
        "investigation",
    ]
    source_identity: Text
    source_revision: Text
    observed_at: datetime
    complete: bool
    payload: dict
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if self.observed_at.tzinfo is None or canonical_json_hash(self.payload) != self.sha256:
            raise ValueError("WORK_EVIDENCE_INTEGRITY_INVALID")
        return self


class WorkRevision(WorkModel):
    case_id: Identifier
    tenant_id: Identifier
    kind: Kind
    revision: Annotated[int, Field(ge=1)]
    title: Text
    content: WorkContent
    evidence: Annotated[list[WorkEvidence], Field(max_length=40)]
    updated_by: Identifier
    updated_at: datetime
    decision_by: Identifier | None
    decision_at: datetime | None
    previous_sha256: Digest | None
    sha256: Digest
    reopened_reason: str | None = None

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("WORK_REVISION_INTEGRITY_INVALID")
        return self


class CreateWorkRequest(WorkModel):
    kind: Kind
    title: Annotated[str, Field(min_length=1, max_length=200)]
    content: WorkContent
    opportunity_case_id: Identifier | None = None
    candidate_ids: Annotated[
        list[Annotated[str, Field(pattern=r"^company-candidate-[a-f0-9]{64}$")]],
        Field(max_length=10),
    ] = []
    market_query: Annotated[str, Field(max_length=120)] = ""
    market_family: Annotated[str, Field(max_length=80)] = ""

    @model_validator(mode="after")
    def scope_binding(self) -> Self:
        if len(self.candidate_ids) != len(set(self.candidate_ids)):
            raise ValueError("CANDIDATE_SELECTION_DUPLICATE")
        if (self.kind == "opportunity") != bool(self.opportunity_case_id):
            raise ValueError("OPPORTUNITY_CASE_REQUIRED")
        if self.kind in {"shortlist", "relationship"} and not self.candidate_ids:
            raise ValueError("EXPLICIT_CANDIDATE_REQUIRED")
        if self.kind == "relationship" and len(self.candidate_ids) != 1:
            raise ValueError("SINGLE_RELATIONSHIP_SUBJECT_REQUIRED")
        if self.kind not in {"shortlist", "relationship"} and self.candidate_ids:
            raise ValueError("CANDIDATES_NOT_APPLICABLE")
        return self


class CreateScenarioWorkRequest(CreateWorkRequest):
    """A scenario save binds the complete input into the operation digest."""

    kind: Literal["market"] = "market"
    scenario: ScenarioRequest

    @model_validator(mode="after")
    def scenario_scope(self) -> Self:
        scope = self.scenario.scope
        if (
            self.title != self.scenario.title
            or self.content.scope.question != scope.question
            or self.content.scope.geography != scope.geography
            or self.content.scope.as_of != scope.as_of
            or self.market_query
            or self.market_family
        ):
            raise ValueError("SCENARIO_WORK_SCOPE_MISMATCH")
        return self


class UpdateWorkRequest(WorkModel):
    expected_revision: Annotated[int, Field(ge=1)]
    content: WorkContent


class IssueWorkReport(WorkModel):
    expected_revision: Annotated[int, Field(ge=1)]


class RefreshWorkRequest(WorkModel):
    expected_revision: Annotated[int, Field(ge=1)]


class WorkSummary(WorkModel):
    case_id: Identifier
    kind: Kind
    title: Text
    revision: int
    owner: Identifier
    status: str
    updated_at: datetime
    updated_by: Identifier


class WorkPage(WorkModel):
    items: list[WorkSummary]
    next_cursor: str | None


class OwnerChange(WorkModel):
    """Before/after routing between two consecutive retained revisions."""

    scope: Literal["case", "task"]
    task_id: Identifier | None = None
    before: Identifier
    after: Identifier

    @model_validator(mode="after")
    def target(self) -> Self:
        if (self.scope == "task") != (self.task_id is not None) or self.before == self.after:
            raise ValueError("OWNER_CHANGE_INVALID")
        return self


def owner_changes(before: WorkContent | None, after: WorkContent) -> list[OwnerChange]:
    """Case owner and existing-task assignee changes; a new task is an assignment."""
    if before is None:
        return []
    changes = []
    if before.owner != after.owner:
        changes.append(OwnerChange(scope="case", before=before.owner, after=after.owner))
    prior = {task.task_id: task.owner for task in before.tasks}
    for task in after.tasks:
        if task.task_id in prior and prior[task.task_id] != task.owner:
            changes.append(
                OwnerChange(
                    scope="task", task_id=task.task_id, before=prior[task.task_id], after=task.owner
                )
            )
    return changes


class WorkHistoryItem(WorkSummary):
    """A retained revision with its routing diff against the preceding revision."""

    reopened_reason: str | None
    owner_changes: Annotated[list[OwnerChange], Field(max_length=101)]


class WorkHistoryPage(WorkModel):
    items: list[WorkHistoryItem]
    next_cursor: str | None


def quote_comparison(shortlist: Shortlist, as_of: date) -> dict:
    """Exact compatible quote basis; no FX, unit conversion or inferred shipping."""
    quotes = [candidate.quote for candidate in shortlist.candidates]
    reasons: list[str] = []
    if len(quotes) < 2:
        reasons.append("AT_LEAST_TWO_QUOTES_REQUIRED")
    if any(quote is None for quote in quotes):
        reasons.append("QUOTE_MISSING")
    present = [quote for quote in quotes if quote is not None]
    if any(not quote.quoted_on <= as_of <= quote.valid_until for quote in present):
        reasons.append("QUOTE_OUTSIDE_VALIDITY")
    bases = {
        (q.currency, q.quantity, q.unit, q.tax_basis, q.delivery_basis, q.incoterm) for q in present
    }
    if len(bases) != 1:
        reasons.append("QUOTE_BASES_INCOMPATIBLE")
    return {
        "comparable": not reasons,
        "reasons": reasons,
        "ranking": []
        if reasons
        else [
            {
                "evidence_id": c.evidence_id,
                "total": str(c.quote.total),
                "unit_price": str(c.quote.total / c.quote.quantity),
            }
            for c in sorted(shortlist.candidates, key=lambda c: (c.quote.total, c.evidence_id))
        ],
    }


def approval_gaps(
    content: WorkContent, as_of: date, *, has_published_policy: bool = False
) -> list[str]:
    gaps = []
    if not all(
        (
            content.scope.relationship,
            content.scope.activity,
            content.scope.policy_name,
            content.scope.policy_version,
        )
    ):
        gaps.append("REVIEW_CONTEXT_INCOMPLETE")
    if not content.checks or (
        not has_published_policy and not any(c.required for c in content.checks)
    ):
        gaps.append("REQUIRED_CHECK_POLICY_MISSING")
    for check in content.checks:
        if check.required and (
            check.execution != "succeeded"
            or check.identity != "corroborated"
            or check.outcome not in {"no_match_within_scope", "candidate_finding", "not_applicable"}
            or check.review not in {"accepted", "rejected_match"}
            or not check.receipt
            or not check.valid_until
            or check.valid_until < as_of
        ):
            gaps.append(check.check_id)
    return gaps
