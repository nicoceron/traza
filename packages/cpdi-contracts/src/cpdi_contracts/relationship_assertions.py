"""Case-private human relationship assertions, never canonical public graph edges."""

from datetime import date
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.commercial_assessments import BoundCitation, DocumentCitation

Identifier = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Reason = Annotated[str, Field(min_length=10, max_length=2000)]
EntityKind = Literal["company", "site", "project", "brand"]
Relation = Literal["supplies_to", "operates_at", "participates_in", "uses_brand"]
Review = Literal["proposed", "accepted", "rejected", "disputed", "withdrawn"]
TARGET_KINDS = {
    "supplies_to": "company",
    "operates_at": "site",
    "participates_in": "project",
    "uses_brand": "brand",
}


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DirectoryEndpoint(Model):
    kind: Literal["directory"] = "directory"
    evidence_id: Identifier
    evidence_sha256: Digest


class DocumentEndpoint(Model):
    kind: Literal["document"] = "document"
    entity_kind: EntityKind
    citation: DocumentCitation


Endpoint = Annotated[DirectoryEndpoint | DocumentEndpoint, Field(discriminator="kind")]


def endpoint_kind(endpoint: Endpoint) -> str:
    return "company" if endpoint.kind == "directory" else endpoint.entity_kind


class RelationshipTerms(Model):
    source: Endpoint
    target: Endpoint
    relation: Relation
    as_of: date
    valid_from: date | None = None
    valid_to: date | None = None
    date_basis: Literal["reviewer_declared"] = "reviewer_declared"

    @model_validator(mode="after")
    def meaning(self) -> Self:
        if (
            endpoint_kind(self.source) != "company"
            or endpoint_kind(self.target) != TARGET_KINDS[self.relation]
        ):
            raise ValueError("RELATIONSHIP_ENDPOINT_TYPES_INVALID")
        source = self.source.model_dump(mode="json")
        target = self.target.model_dump(mode="json")
        # Changing the human kind of one extraction does not create another endpoint.
        if self.source.kind == self.target.kind == "document":
            source, target = source["citation"], target["citation"]
        if source == target:
            raise ValueError("RELATIONSHIP_SELF_REFERENCE")
        if self.valid_from and self.valid_to and self.valid_from > self.valid_to:
            raise ValueError("RELATIONSHIP_DATES_INVALID")
        return self


class BoundEndpoint(Model):
    selection: Endpoint
    label_sha256: Digest
    citation: BoundCitation | None = None

    @model_validator(mode="after")
    def bound(self) -> Self:
        if (self.selection.kind == "document") != (self.citation is not None):
            raise ValueError("RELATIONSHIP_ENDPOINT_BINDING_INVALID")
        if self.citation and self.citation.selection != self.selection.citation:
            raise ValueError("RELATIONSHIP_ENDPOINT_BINDING_INVALID")
        return self


class ExpectedWork(Model):
    expected_revision: Annotated[int, Field(ge=1)]
    expected_sha256: Digest


class RecordRelationship(ExpectedWork):
    assertion_id: Identifier
    prior_sha256: Digest | None = None
    terms: RelationshipTerms
    citations: Annotated[list[DocumentCitation], Field(min_length=1, max_length=4)]
    rationale: Reason

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len({canonical_json_hash(item) for item in self.citations}) != len(self.citations):
            raise ValueError("RELATIONSHIP_CITATION_DUPLICATE")
        return self


class ReviewRelationship(ExpectedWork):
    assertion_sha256: Digest
    review: Literal["accepted", "rejected", "disputed"]
    rationale: Reason


class WithdrawRelationship(ExpectedWork):
    assertion_sha256: Digest
    rationale: Reason


class RelationshipAssertion(Model):
    schema_version: Literal["private-relationship/1"] = "private-relationship/1"
    assertion_id: Identifier
    version: Annotated[int, Field(ge=1)]
    terms: RelationshipTerms
    source: BoundEndpoint
    target: BoundEndpoint
    citations: Annotated[list[BoundCitation], Field(min_length=1, max_length=4)]
    scope_sha256: Digest
    rationale: Reason
    material_authors: Annotated[list[Identifier], Field(min_length=1, max_length=100)]
    review: Review
    review_reason: Annotated[str, Field(max_length=2000)]
    reviewed_by: Identifier | None
    reviewed_at: AwareDatetime | None
    updated_by: Identifier
    updated_at: AwareDatetime
    previous_sha256: Digest | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if self.source.selection != self.terms.source or self.target.selection != self.terms.target:
            raise ValueError("RELATIONSHIP_ENDPOINT_BINDING_INVALID")
        if any(item.selection.kind != "document_extraction" for item in self.citations):
            raise ValueError("RELATIONSHIP_DOCUMENT_SUPPORT_REQUIRED")
        if self.material_authors != sorted(set(self.material_authors)):
            raise ValueError("RELATIONSHIP_AUTHORS_INVALID")
        if (self.version == 1) != (self.previous_sha256 is None):
            raise ValueError("RELATIONSHIP_PREDECESSOR_INVALID")
        reviewed = self.review != "proposed"
        if (reviewed and (self.reviewed_by is None or self.reviewed_at is None)) or (
            not reviewed and (self.reviewed_by is not None or self.reviewed_at is not None)
        ):
            raise ValueError("RELATIONSHIP_REVIEW_BINDING_INVALID")
        if (reviewed and len(self.review_reason) < 10) or (not reviewed and self.review_reason):
            raise ValueError("RELATIONSHIP_REVIEW_REASON_INVALID")
        if self.review == "accepted" and self.reviewed_by in self.material_authors:
            raise ValueError("RELATIONSHIP_INDEPENDENT_REVIEW_REQUIRED")
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("RELATIONSHIP_HASH_INVALID")
        return self


class RelationshipInterpretation(Model):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    assertion_id: Identifier
    assertion_sha256: Digest
    evidence_state: Literal[
        "current",
        "assertion_changed",
        "scope_changed",
        "evidence_changed",
        "evidence_unavailable",
        "withdrawn",
    ]
    date_coverage: Literal["within_declared_interval", "outside_declared_interval", "unknown"]
    source_label: str | None = None
    target_label: str | None = None
    quotes: Annotated[list[str], Field(max_length=4)] = []


class RelationshipView(Model):
    tenant_id: Identifier
    case_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    work_sha256: Digest
    checked_at: AwareDatetime
    items: Annotated[list[RelationshipInterpretation], Field(max_length=20)]
