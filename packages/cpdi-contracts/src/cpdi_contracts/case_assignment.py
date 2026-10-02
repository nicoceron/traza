"""Finite, exact-revision owner assignment; no query-wide or task reassignment."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import canonical_json_hash

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class AssignmentModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AssignmentSelection(AssignmentModel):
    case_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    sha256: Digest


class AssignmentInput(AssignmentModel):
    target_owner: Identifier
    items: Annotated[list[AssignmentSelection], Field(min_length=1, max_length=50)]

    @model_validator(mode="after")
    def finite_unique(self) -> Self:
        ids = [item.case_id for item in self.items]
        if ids != sorted(set(ids)):
            raise ValueError("ASSIGNMENT_SORTED_UNIQUE_REQUIRED")
        return self


class AssignmentPreviewItem(AssignmentSelection):
    title: Annotated[str, Field(min_length=1, max_length=300)]
    owner: Identifier
    decision: str


class AssignmentPreview(AssignmentModel):
    schema_version: Literal["case-assignment-preview/1"] = "case-assignment-preview/1"
    tenant_id: Identifier
    principal_id: Identifier
    target_owner: Identifier
    target_membership_sha256: Digest
    items: Annotated[list[AssignmentPreviewItem], Field(min_length=1, max_length=50)]
    effect: Literal["owner_only_preserve_tasks_and_decision"] = (
        "owner_only_preserve_tasks_and_decision"
    )
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("ASSIGNMENT_PREVIEW_HASH_INVALID")
        return self


class ConfirmAssignment(AssignmentInput):
    preview_sha256: Digest


class AssignmentResult(AssignmentSelection):
    previous_revision: Annotated[int, Field(ge=1)]
    previous_sha256: Digest
    previous_owner: Identifier

    @model_validator(mode="after")
    def next_revision(self) -> Self:
        if self.revision != self.previous_revision + 1:
            raise ValueError("ASSIGNMENT_RESULT_REVISION_INVALID")
        return self


class AssignmentReceipt(AssignmentModel):
    schema_version: Literal["case-assignment-receipt/1"] = "case-assignment-receipt/1"
    tenant_id: Identifier
    principal_id: Identifier
    target_owner: Identifier
    target_membership_sha256: Digest
    operation_key_sha256: Digest
    request_sha256: Digest
    preview_sha256: Digest
    items: Annotated[list[AssignmentResult], Field(min_length=1, max_length=50)]
    recorded_at: AwareDatetime
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        ids = [item.case_id for item in self.items]
        if ids != sorted(set(ids)):
            raise ValueError("ASSIGNMENT_RESULT_SCOPE_INVALID")
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("ASSIGNMENT_RECEIPT_HASH_INVALID")
        return self


def assignment_request_hash(body):
    return canonical_json_hash(
        {"action": "case_owner_assignment", "body": body.model_dump(mode="json")}
    )
