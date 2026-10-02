"""Human commercial assessments with exact retained evidence, never certification."""

from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.documents import PageLocator

Id = Annotated[str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Text = Annotated[str, Field(min_length=1, max_length=1000)]
Outcome = Literal["supported", "contradicted", "unknown"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SourceTextCitation(Model):
    kind: Literal["source_text"] = "source_text"
    evidence_id: Id
    evidence_sha256: Digest
    observation_id: Id
    field: Literal["description"] = "description"
    start: Annotated[int, Field(ge=0, le=100_000)]
    end: Annotated[int, Field(ge=1, le=100_000)]
    quote_sha256: Digest

    @model_validator(mode="after")
    def span(self) -> Self:
        if not 0 < self.end - self.start <= 2000:
            raise ValueError("COMMERCIAL_CITATION_SPAN_INVALID")
        return self


class DocumentCitation(Model):
    kind: Literal["document_extraction"] = "document_extraction"
    extraction_id: Id
    extraction_revision: Annotated[int, Field(ge=1)]
    extraction_sha256: Digest
    document_id: Id
    document_revision: Annotated[int, Field(ge=1)]
    document_sha256: Digest


Citation = Annotated[SourceTextCitation | DocumentCitation, Field(discriminator="kind")]


class CertificateDimension(Model):
    """An analyst's scoped assertion, not a machine finding or official grant."""

    target: Annotated[str, Field(min_length=1, max_length=5000)]
    observed: Annotated[str, Field(max_length=1000)] = ""
    coverage: Literal["within_scope", "outside_scope", "unknown"] = "unknown"
    citation_indexes: Annotated[list[Annotated[int, Field(ge=0, le=3)]], Field(max_length=4)] = []

    @model_validator(mode="after")
    def support(self) -> Self:
        if self.coverage != "unknown" and (not self.observed or not self.citation_indexes):
            raise ValueError("CERTIFICATE_DIMENSION_CITATION_REQUIRED")
        if len(self.citation_indexes) != len(set(self.citation_indexes)):
            raise ValueError("COMMERCIAL_CITATION_DUPLICATE")
        return self


class CertificateScope(Model):
    document_kind: Literal["supplier_certificate", "issuer_accreditation"]
    issuer: Text
    holder: CertificateDimension
    activity: CertificateDimension
    site: CertificateDimension
    product: CertificateDimension
    valid_from: date | None = None
    valid_until: date | None = None

    @model_validator(mode="after")
    def dates(self) -> Self:
        if self.valid_from and self.valid_until and self.valid_until < self.valid_from:
            raise ValueError("CERTIFICATE_DATES_INVALID")
        return self


class RecordCommercialAssessment(Model):
    expected_revision: Annotated[int, Field(ge=1)]
    assessment_id: Id
    kind: Literal["specification_fit", "certificate_scope"]
    candidate_evidence_id: Id | None = None
    requirement: Text
    conclusion: Outcome
    rationale: Annotated[str, Field(min_length=10, max_length=2000)]
    citations: Annotated[list[Citation], Field(max_length=4)] = []
    certificate: CertificateScope | None = None

    @model_validator(mode="after")
    def bound(self) -> Self:
        if (self.kind == "certificate_scope") != (self.certificate is not None):
            raise ValueError("COMMERCIAL_KIND_SCOPE_INVALID")
        if self.kind == "certificate_scope" and not self.candidate_evidence_id:
            raise ValueError("CERTIFICATE_CANDIDATE_REQUIRED")
        if self.conclusion != "unknown" and not self.citations:
            raise ValueError("COMMERCIAL_SUPPORT_REQUIRED")
        if len({canonical_json_hash(c) for c in self.citations}) != len(self.citations):
            raise ValueError("COMMERCIAL_CITATION_DUPLICATE")
        if self.certificate:
            if any(c.kind != "document_extraction" for c in self.citations):
                raise ValueError("CERTIFICATE_DOCUMENT_REQUIRED")
            dimensions = [
                getattr(self.certificate, key) for key in ("holder", "activity", "site", "product")
            ]
            if any(i >= len(self.citations) for d in dimensions for i in d.citation_indexes):
                raise ValueError("CERTIFICATE_CITATION_INDEX_INVALID")
            if self.conclusion == "supported" and (
                self.certificate.document_kind != "supplier_certificate"
                or not self.certificate.valid_from
                or not self.certificate.valid_until
                or any(d.coverage != "within_scope" for d in dimensions)
            ):
                raise ValueError("CERTIFICATE_SCOPE_INCOMPLETE")
        return self


class BoundCitation(Model):
    selection: Citation
    provenance: Literal["official_publication", "counterparty_declaration", "customer_record"]
    processing: Literal["original_observation", "extracted_value", "analyst_transcription"]
    source_identity: str
    source_revision: str
    artifact_sha256: Digest
    locator: PageLocator | None = None
    extraction_review: Literal["unreviewed", "accepted", "rejected", "needs_information"] | None = (
        None
    )
    quote_sha256: Digest


class CommercialAssessment(Model):
    schema_version: Literal["commercial-assessment/1"] = "commercial-assessment/1"
    assessment_id: Id
    kind: Literal["specification_fit", "certificate_scope"]
    candidate_evidence_id: Id | None
    scope_sha256: Digest
    requirement: Text
    conclusion: Outcome
    rationale: Annotated[str, Field(min_length=10, max_length=2000)]
    citations: Annotated[list[BoundCitation], Field(max_length=4)]
    certificate: CertificateScope | None
    assessed_by: Id
    assessed_at: datetime
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("COMMERCIAL_ASSESSMENT_HASH_INVALID")
        return self


class AssessmentInterpretation(Model):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    assessment_id: Id
    assessment_sha256: Digest
    status: Literal[
        "current_human_assessment",
        "scope_changed",
        "evidence_changed",
        "evidence_unavailable",
        "expired",
        "not_yet_valid",
        "issuer_only",
        "unknown",
        "contradicted",
    ]
    # Quotes are current authorized display data, never part of immutable work.
    quotes: Annotated[list[Annotated[str, Field(max_length=2000)]], Field(max_length=4)] = []


class CommercialAssessmentView(Model):
    tenant_id: Id
    case_id: Id
    revision: Annotated[int, Field(ge=1)]
    work_sha256: Digest
    checked_at: datetime
    items: Annotated[list[AssessmentInterpretation], Field(max_length=20)]
