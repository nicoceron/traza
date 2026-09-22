"""Private reviewed source-to-subject assertions, never canonical entity merges."""

import re
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.workflows import WorkEvidence

Identifier = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Reason = Annotated[str, Field(min_length=3, max_length=2000)]


class MappingModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ObservationPointer(MappingModel):
    case_id: Identifier
    work_revision: Annotated[int, Field(ge=1)]
    work_sha256: Digest
    evidence_id: Identifier
    evidence_sha256: Digest


class CreateIdentityMapping(MappingModel):
    subject: ObservationPointer
    source: ObservationPointer
    purpose: Reason
    rationale: Reason


class ReplaceIdentityObservations(CreateIdentityMapping):
    expected_revision: Annotated[int, Field(ge=1)]
    expected_sha256: Digest


class ReviewIdentityMapping(MappingModel):
    expected_revision: Annotated[int, Field(ge=1)]
    expected_sha256: Digest
    decision: Literal["accepted", "rejected", "disputed"]
    rationale: Reason


class RetainedIdentityObservation(MappingModel):
    pointer: ObservationPointer
    evidence: WorkEvidence

    @model_validator(mode="after")
    def binding(self) -> Self:
        if self.evidence.kind != "directory" or (
            self.pointer.evidence_id,
            self.pointer.evidence_sha256,
        ) != (self.evidence.evidence_id, self.evidence.sha256):
            raise ValueError("IDENTITY_OBSERVATION_BINDING_INVALID")
        payload = self.evidence.payload
        if (
            payload.get("candidate_id") != self.evidence.source_identity
            or payload.get("revision_id") != self.evidence.source_revision
            or not isinstance(payload.get("name"), str)
            or not payload["name"].strip()
            or not isinstance(payload.get("identifier_scheme"), str)
            or not payload["identifier_scheme"]
            or not isinstance(payload.get("source_ids"), list)
            or not payload["source_ids"]
            or any(not isinstance(source, str) or not source for source in payload["source_ids"])
            or not isinstance(payload.get("evidence_page_sha256"), list)
            or not payload["evidence_page_sha256"]
            or any(
                not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)
                for digest in payload["evidence_page_sha256"]
            )
        ):
            raise ValueError("IDENTITY_SOURCE_PROVENANCE_REQUIRED")
        return self


class IdentityMappingRevision(MappingModel):
    schema_version: Literal["identity-mapping/1"] = "identity-mapping/1"
    mapping_id: Identifier
    tenant_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    subject: RetainedIdentityObservation
    source: RetainedIdentityObservation
    purpose: Reason
    status: Literal["unresolved", "accepted", "rejected", "disputed"]
    rationale: Reason
    classification: Literal["tenant_reviewed_assertion"] = "tenant_reviewed_assertion"
    canonical_merge: Literal[False] = False
    official_verification: Literal[False] = False
    updated_by: Identifier
    updated_at: AwareDatetime
    previous_sha256: Digest | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("IDENTITY_MAPPING_HASH_INVALID")
        if (self.revision == 1) != (self.previous_sha256 is None):
            raise ValueError("IDENTITY_MAPPING_PREDECESSOR_INVALID")
        return self


class IdentityMappingView(MappingModel):
    record: IdentityMappingRevision
    subject_current: bool
    source_current: bool
    effective_state: Literal["unresolved", "accepted", "rejected", "disputed", "stale"]

    @model_validator(mode="after")
    def validity(self) -> Self:
        expected = self.record.status if self.subject_current and self.source_current else "stale"
        if self.effective_state != expected:
            raise ValueError("IDENTITY_MAPPING_EFFECTIVE_STATE_INVALID")
        return self


class IdentityMappingPage(MappingModel):
    items: Annotated[list[IdentityMappingView], Field(max_length=20)]
    next_cursor: str | None


class IdentityMappingHistory(MappingModel):
    items: Annotated[list[IdentityMappingRevision], Field(max_length=20)]
    next_cursor: str | None
