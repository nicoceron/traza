"""Evidence-bound private product feedback; never an identity or source approval."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import canonical_json_hash

Identifier = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Explanation = Annotated[str, Field(min_length=3, max_length=2000)]


class FeedbackModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SubmitFeedback(FeedbackModel):
    case_id: Identifier
    case_revision: Annotated[int, Field(ge=1)]
    case_sha256: Digest
    evidence_id: Identifier
    evidence_sha256: Digest
    category: Literal["wrong_subject", "wrong_meaning", "missing_source", "irrelevant_result"]
    explanation: Explanation
    expected_behavior: Explanation


class TriageFeedback(FeedbackModel):
    expected_revision: Annotated[int, Field(ge=1)]
    status: Literal["open", "in_review", "resolved", "declined"]
    rationale: Explanation


class FeedbackRevision(FeedbackModel):
    schema_version: Literal["product-feedback/1"] = "product-feedback/1"
    feedback_id: Identifier
    tenant_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    submission: SubmitFeedback
    status: Literal["open", "in_review", "resolved", "declined"]
    rationale: Explanation
    submitted_by: Identifier
    updated_by: Identifier
    updated_at: AwareDatetime
    previous_sha256: Digest | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("FEEDBACK_HASH_MISMATCH")
        return self


class FeedbackPage(FeedbackModel):
    items: Annotated[list[FeedbackRevision], Field(max_length=50)]
    next_cursor: str | None
