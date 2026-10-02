"""Explicit lifecycle review for a single submitted document, never whole-case erasure."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from cpdi_contracts.documents import Digest, DocumentModel, Identifier, Reason, verify_hash

MAX_RETENTION_TEXT_ROWS = 10_000
MAX_RETENTION_TEXT_BYTES = 32 * 1024 * 1024
MAX_RETENTION_REVISIONS = 5_000


class DocumentRetentionPlan(DocumentModel):
    schema_version: Literal["submitted-document-retention/1"] = "submitted-document-retention/1"
    tenant_id: Identifier
    case_id: Identifier
    document_id: Identifier
    document_revision: Annotated[int, Field(ge=1)]
    document_sha256: Digest
    object_sha256: Digest
    object_size_bytes: Annotated[int, Field(ge=1)]
    lifecycle_version: Annotated[int, Field(ge=0)]
    retain_until: AwareDatetime | None
    submission_id: Identifier | None
    submission_sha256: Digest | None
    content_rows: Annotated[int, Field(ge=0)]
    content_bytes: Annotated[int, Field(ge=0)]
    extraction_revisions: Annotated[int, Field(ge=0)]
    document_revisions: Annotated[int, Field(ge=1)]
    active_holds: Annotated[int, Field(ge=0)]
    content_inventory_sha256: Digest | None
    linkage_sha256: Digest | None
    eligible: bool
    blockers: Annotated[list[str], Field(max_length=12)]
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if self.eligible != (not self.blockers):
            raise ValueError("DOCUMENT_RETENTION_PLAN_INVALID")
        if self.eligible and not all(
            (
                self.submission_id,
                self.submission_sha256,
                self.retain_until,
                self.content_inventory_sha256,
                self.linkage_sha256,
            )
        ):
            raise ValueError("DOCUMENT_RETENTION_PLAN_INVALID")
        verify_hash(self, "DOCUMENT_RETENTION_PLAN_HASH")
        return self


class RetireSubmittedDocument(DocumentModel):
    expected_revision: Annotated[int, Field(ge=1)]
    plan_sha256: Digest
    confirm_document_id: Identifier
    reason: Reason
