"""Accountable finding review inside an existing immutable workflow task."""

from datetime import date
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Identifier = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Reason = Annotated[str, Field(min_length=10, max_length=4000)]


class EscalationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class EscalationEvidence(EscalationModel):
    evidence_id: Identifier
    sha256: Digest
    source_identity: Annotated[str, Field(min_length=1, max_length=1000)]
    source_revision: Annotated[str, Field(min_length=1, max_length=1000)]


class EscalationBasis(EscalationModel):
    case_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    work_sha256: Digest
    check_id: Identifier
    check_sha256: Digest
    material_sha256: Digest
    policy_id: Identifier
    policy_revision: Annotated[int, Field(ge=1)]
    policy_sha256: Digest
    evidence: Annotated[list[EscalationEvidence], Field(min_length=2, max_length=40)]


class EscalationResolution(EscalationModel):
    reviewed_revision: Annotated[int, Field(ge=1)]
    reviewed_sha256: Digest
    actor: Identifier
    recorded_at: AwareDatetime
    review: Literal["accepted", "rejected_match", "needs_information"]
    rationale: Reason
    receipt: Annotated[str, Field(min_length=1, max_length=4000)]


class ReviewEscalation(EscalationModel):
    schema_version: Literal["review-escalation/1"] = "review-escalation/1"
    requested_by: Identifier
    requested_at: AwareDatetime
    reason: Reason
    basis: EscalationBasis
    assignment_sha256: Digest
    routing_reason: Annotated[str, Field(max_length=4000)] = ""
    material_changed: bool = False
    superseded_by: Identifier | None = None
    resolution: EscalationResolution | None = None


class EscalationVersion(EscalationModel):
    expected_revision: Annotated[int, Field(ge=1)]
    expected_sha256: Digest


class RequestEscalation(EscalationVersion):
    check_id: Identifier
    check_sha256: Digest
    assignee: Identifier
    due_date: date
    reason: Reason


class ChangeEscalation(EscalationVersion):
    action: Literal["reassign", "rebase", "resolve", "cancel"]
    reason: Reason
    assignee: Identifier | None = None
    due_date: date | None = None
    review: Literal["accepted", "rejected_match", "needs_information"] | None = None
    receipt: Annotated[str, Field(max_length=4000)] = ""

    @model_validator(mode="after")
    def action_fields(self) -> Self:
        if self.action == "reassign":
            if self.assignee is None or self.due_date is None:
                raise ValueError("ESCALATION_ASSIGNMENT_REQUIRED")
        elif self.assignee is not None or self.due_date is not None:
            raise ValueError("ESCALATION_ASSIGNMENT_NOT_APPLICABLE")
        if self.action == "resolve":
            if self.review is None or not self.receipt:
                raise ValueError("ESCALATION_REVIEW_REQUIRED")
        elif self.review is not None or self.receipt:
            raise ValueError("ESCALATION_REVIEW_NOT_APPLICABLE")
        return self
