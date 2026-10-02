"""Quarantined tenant documents and analyst extraction records.

Uploaded bytes are customer records or counterparty declarations. No state in this
module can make a document an official publication: scanning, extraction,
corroboration and human review are independent dimensions that never change the
recorded provenance. Private text (file names, page text, quotes and values) is kept
outside immutable revisions so the deletion workflow can remove it while retaining
hash-only receipts.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Self
from urllib.parse import quote

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from cpdi_contracts import canonical_json_hash

Identifier = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Actor = Annotated[str, Field(min_length=1, max_length=200)]
Reason = Annotated[str, Field(min_length=10, max_length=2000)]
Code = Annotated[str, Field(max_length=80, pattern=r"^(?:[A-Z][A-Z0-9_]{1,79})?$")]
ValueKind = Literal["text", "date", "number", "identifier", "percentage"]

MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
MAX_PAGES = 200
MAX_PAGE_CHARS = 20_000
MAX_QUOTE_CHARS = 2_000
MediaType = Literal["application/pdf", "image/png", "image/jpeg"]
MEDIA_EXTENSIONS: dict[str, tuple[str, ...]] = {
    "application/pdf": (".pdf",),
    "image/png": (".png",),
    "image/jpeg": (".jpg", ".jpeg"),
}
Provenance = Literal["counterparty_declaration", "customer_record"]
Quarantine = Literal[
    "received", "scanning", "clean", "infected", "scan_unavailable", "deletion_pending", "deleted"
]
ExtractionStatus = Literal[
    "not_started",
    "queued",
    "running",
    "completed",
    "no_text_layer",
    "failed",
    "not_applicable",
    "withdrawn",
]
Review = Literal["unreviewed", "accepted", "rejected", "needs_information"]
Corroboration = Literal["not_corroborated", "corroborated", "contradicted"]
WorkStep = Literal["scan", "extract", "purge", "abandon"]


class DocumentModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


def verify_hash(model: BaseModel, code: str) -> None:
    """Reject a retained record whose canonical payload differs from its sha256."""
    payload = model.model_dump(mode="json", exclude={"sha256"})
    if canonical_json_hash(payload) != model.sha256:
        raise ValueError(code)


class StoredObject(DocumentModel):
    """P03 reference under the tenant-scoped document prefix; never a public URL."""

    bucket: Annotated[str, Field(min_length=1, max_length=128)]
    key: Annotated[str, Field(min_length=1, max_length=512, pattern=r"^tenant-documents/")]
    sha256: Digest
    size_bytes: Annotated[int, Field(ge=1, le=MAX_DOCUMENT_BYTES)]


class ScanResult(DocumentModel):
    outcome: Literal["clean", "infected", "unavailable"]
    engine: Annotated[str, Field(max_length=200)] = ""
    signature: Annotated[str, Field(max_length=200)] = ""
    reason_code: Code = ""
    attempt: Annotated[int, Field(ge=0, le=100)]
    scanned_at: AwareDatetime

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (self.outcome == "infected") != bool(self.signature):
            raise ValueError("SCAN_SIGNATURE_INCONSISTENT")
        if (self.outcome == "unavailable") != bool(self.reason_code):
            raise ValueError("SCAN_REASON_INCONSISTENT")
        return self


class ExtractionSummary(DocumentModel):
    status: ExtractionStatus = "not_started"
    page_count: Annotated[int, Field(ge=0, le=MAX_PAGES)] | None = None
    pages_with_text: Annotated[int, Field(ge=0, le=MAX_PAGES)] = 0
    truncated_pages: Annotated[list[Annotated[int, Field(ge=1)]], Field(max_length=MAX_PAGES)] = []
    reason_code: Code = ""
    pages_sha256: Digest | None = None
    completed_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        finished = self.status in {"completed", "no_text_layer"}
        if finished != (self.pages_sha256 is not None and self.page_count is not None):
            raise ValueError("EXTRACTION_SUMMARY_INCONSISTENT")
        if self.status in {"failed", "not_applicable"} and not self.reason_code:
            raise ValueError("EXTRACTION_REASON_REQUIRED")
        if self.status == "no_text_layer" and self.pages_with_text:
            raise ValueError("EXTRACTION_SUMMARY_INCONSISTENT")
        return self


class DocumentRetentionBinding(DocumentModel):
    """Exact reviewed retention scope, without private text or submission values."""

    plan_sha256: Digest
    document_revision: Annotated[int, Field(ge=1)]
    document_sha256: Digest
    lifecycle_version: Annotated[int, Field(ge=1)]
    retain_until: AwareDatetime
    submission_id: Identifier
    submission_sha256: Digest
    content_inventory_sha256: Digest
    linkage_sha256: Digest
    content_bytes_removed: Annotated[int, Field(ge=0)]
    extraction_revisions_retained: Annotated[int, Field(ge=0)]


class DeletionReceipt(DocumentModel):
    requested_by: Actor
    requested_at: AwareDatetime
    reason: Reason
    object_sha256: Digest
    object_size_bytes: Annotated[int, Field(ge=1, le=MAX_DOCUMENT_BYTES)]
    content_rows_removed: Annotated[int, Field(ge=0)]
    object_deleted: bool = False
    object_deleted_at: AwareDatetime | None = None
    retention: DocumentRetentionBinding | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.object_deleted != (self.object_deleted_at is not None):
            raise ValueError("DELETION_RECEIPT_INCONSISTENT")
        return self


class DocumentRevision(DocumentModel):
    """Immutable, hash-chained state of one stored file; no name or text is embedded."""

    schema_version: Literal["tenant-document/1"] = "tenant-document/1"
    tenant_id: Identifier
    document_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    case_id: Identifier
    case_revision: Annotated[int, Field(ge=1)]
    origin: Literal["customer_upload", "counterparty_submission"]
    provenance: Provenance
    request_id: Identifier | None = None
    requirement_key: Key | None = None
    display_name_sha256: Digest
    media_type: MediaType
    object: StoredObject
    uploaded_by: Actor
    uploaded_at: AwareDatetime
    quarantine: Quarantine
    scan: ScanResult | None = None
    extraction: ExtractionSummary = ExtractionSummary()
    deletion: DeletionReceipt | None = None
    updated_by: Actor
    updated_at: AwareDatetime
    previous_sha256: Digest | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if (self.origin == "counterparty_submission") != (self.request_id is not None):
            raise ValueError("DOCUMENT_ORIGIN_INCONSISTENT")
        if self.origin == "counterparty_submission" and (
            self.provenance != "counterparty_declaration" or self.requirement_key is None
        ):
            raise ValueError("DOCUMENT_ORIGIN_INCONSISTENT")
        expected = {"clean": "clean", "infected": "infected", "scan_unavailable": "unavailable"}
        if self.quarantine in expected and (
            self.scan is None or self.scan.outcome != expected[self.quarantine]
        ):
            raise ValueError("DOCUMENT_SCAN_INCONSISTENT")
        if self.extraction.status not in {"not_started", "withdrawn"} and (
            self.quarantine != "clean"
        ):
            raise ValueError("DOCUMENT_EXTRACTION_REQUIRES_CLEAN")
        if (self.quarantine in {"deletion_pending", "deleted"}) != (self.deletion is not None):
            raise ValueError("DOCUMENT_DELETION_INCONSISTENT")
        if self.quarantine == "deleted" and not (self.deletion and self.deletion.object_deleted):
            raise ValueError("DOCUMENT_DELETION_INCONSISTENT")
        if self.deletion and (
            self.deletion.object_sha256 != self.object.sha256
            or self.deletion.object_size_bytes != self.object.size_bytes
        ):
            raise ValueError("DOCUMENT_DELETION_INCONSISTENT")
        scope = [quote(self.tenant_id, safe="-._~"), quote(self.document_id, safe="-._~")]
        if self.object.key.split("/")[1:3] != scope:
            raise ValueError("DOCUMENT_OBJECT_SCOPE_INVALID")
        verify_hash(self, "DOCUMENT_HASH_MISMATCH")
        return self

    @property
    def releasable(self) -> bool:
        """Only scanner-clean bytes may be viewed, extracted or reviewed."""
        return self.quarantine == "clean"


class DocumentView(DocumentModel):
    """A retained revision plus its separately stored display name, if not deleted."""

    document: DocumentRevision
    display_name: Annotated[str, Field(min_length=1, max_length=200)] | None
    content_available: bool

    @model_validator(mode="after")
    def bound(self) -> Self:
        if self.display_name is not None and (
            canonical_json_hash(self.display_name) != self.document.display_name_sha256
        ):
            raise ValueError("DOCUMENT_NAME_HASH_MISMATCH")
        if self.content_available and self.document.quarantine in {"deletion_pending", "deleted"}:
            raise ValueError("DOCUMENT_DELETED_CONTENT_AVAILABLE")
        return self


class DocumentPage(DocumentModel):
    items: Annotated[list[DocumentView], Field(max_length=50)]
    next_cursor: str | None


class DocumentHistory(DocumentModel):
    items: Annotated[list[DocumentRevision], Field(max_length=50)]
    next_cursor: str | None


class PageText(DocumentModel):
    """Extracted text layer for one page, rendered by clients as inert text only."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    document_id: Identifier
    object_sha256: Digest
    page_number: Annotated[int, Field(ge=1, le=MAX_PAGES)]
    page_count: Annotated[int, Field(ge=1, le=MAX_PAGES)]
    text: Annotated[str, Field(max_length=MAX_PAGE_CHARS)] | None
    text_sha256: Digest
    truncated: bool
    available: bool

    @model_validator(mode="after")
    def bound(self) -> Self:
        if self.page_number > self.page_count or (self.text is None) == self.available:
            raise ValueError("PAGE_TEXT_INCONSISTENT")
        if self.text is not None and canonical_json_hash(self.text) != self.text_sha256:
            raise ValueError("PAGE_TEXT_HASH_MISMATCH")
        return self


class RescanDocument(DocumentModel):
    expected_revision: Annotated[int, Field(ge=1)]


class DeleteDocument(DocumentModel):
    expected_revision: Annotated[int, Field(ge=1)]
    reason: Reason
    confirm_document_id: Identifier


class PageLocator(DocumentModel):
    """Exact page evidence. A text-layer span is re-verified against the page hash."""

    document_id: Identifier
    object_sha256: Digest
    page_number: Annotated[int, Field(ge=1, le=MAX_PAGES)]
    method: Literal["text_layer_span", "manual_transcription"]
    start: Annotated[int, Field(ge=0, le=MAX_PAGE_CHARS)] | None = None
    end: Annotated[int, Field(ge=1, le=MAX_PAGE_CHARS)] | None = None
    page_text_sha256: Digest | None = None
    quote_sha256: Digest

    @model_validator(mode="after")
    def span(self) -> Self:
        spanned = self.method == "text_layer_span"
        values = (self.start, self.end, self.page_text_sha256)
        if spanned != all(value is not None for value in values):
            raise ValueError("LOCATOR_SPAN_INCONSISTENT")
        if not spanned and any(value is not None for value in values):
            raise ValueError("LOCATOR_SPAN_INCONSISTENT")
        if spanned and not 0 < self.end - self.start <= MAX_QUOTE_CHARS:
            raise ValueError("LOCATOR_SPAN_INVALID")
        return self


class CorroborationLink(DocumentModel):
    kind: Literal["case_evidence", "document", "extraction", "submission"]
    reference_id: Identifier
    reference_sha256: Digest


class RecordExtraction(DocumentModel):
    document_id: Identifier
    document_revision: Annotated[int, Field(ge=1)]
    document_sha256: Digest
    page_number: Annotated[int, Field(ge=1, le=MAX_PAGES)]
    method: Literal["text_layer_span", "manual_transcription"]
    start: Annotated[int, Field(ge=0, le=MAX_PAGE_CHARS)] | None = None
    end: Annotated[int, Field(ge=1, le=MAX_PAGE_CHARS)] | None = None
    quote: Annotated[str, Field(min_length=1, max_length=MAX_QUOTE_CHARS)]
    label: Annotated[str, Field(min_length=1, max_length=200)]
    value: Annotated[str, Field(min_length=1, max_length=1000)]
    value_kind: ValueKind = "text"
    request_field_id: Key | None = None

    @model_validator(mode="after")
    def span(self) -> Self:
        spanned = self.method == "text_layer_span"
        if spanned != (self.start is not None and self.end is not None):
            raise ValueError("LOCATOR_SPAN_INCONSISTENT")
        if not spanned and (self.start is not None or self.end is not None):
            raise ValueError("LOCATOR_SPAN_INCONSISTENT")
        return self


class CorrectionValue(RecordExtraction):
    quote: Annotated[
        str, StringConstraints(strip_whitespace=False, min_length=1, max_length=MAX_QUOTE_CHARS)
    ]


class CorrectExtraction(DocumentModel):
    """Replace a value under the same identity; no review or provenance is inherited."""

    expected_revision: Annotated[int, Field(ge=1)]
    expected_sha256: Digest
    replacement: CorrectionValue
    reason: Reason


class ReviewExtraction(DocumentModel):
    expected_revision: Annotated[int, Field(ge=1)]
    review: Review
    corroboration: Corroboration
    links: Annotated[list[CorroborationLink], Field(max_length=10)] = []
    rationale: Reason


class ExtractionRevision(DocumentModel):
    """An analyst-recorded value bound to exact document bytes and page evidence.

    Provenance is copied from the document and cannot be changed by review or
    corroboration: an accepted, corroborated declaration remains a declaration.
    """

    schema_version: Literal["document-extraction/1"] = "document-extraction/1"
    tenant_id: Identifier
    extraction_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    case_id: Identifier
    document_id: Identifier
    provenance: Provenance
    processing: Literal["extracted_value", "analyst_transcription"]
    locator: PageLocator
    label: Annotated[str, Field(min_length=1, max_length=200)]
    value_sha256: Digest
    value_kind: ValueKind
    request_field_id: Key | None
    review: Review = "unreviewed"
    corroboration: Corroboration = "not_corroborated"
    links: Annotated[list[CorroborationLink], Field(max_length=10)] = []
    rationale: Annotated[str, Field(max_length=2000)] = ""
    recorded_by: Identifier
    updated_by: Identifier
    updated_at: AwareDatetime
    previous_sha256: Digest | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if (self.processing == "extracted_value") != (self.locator.method == "text_layer_span"):
            raise ValueError("EXTRACTION_PROCESSING_INCONSISTENT")
        if self.locator.document_id != self.document_id:
            raise ValueError("EXTRACTION_LOCATOR_SCOPE")
        if self.corroboration != "not_corroborated" and not self.links:
            raise ValueError("CORROBORATION_EVIDENCE_REQUIRED")
        reviewed = self.review != "unreviewed" or self.corroboration != "not_corroborated"
        if reviewed and len(self.rationale) < 10:
            raise ValueError("REVIEW_RATIONALE_REQUIRED")
        if any(
            link.kind == "extraction" and link.reference_id == self.extraction_id
            for link in self.links
        ):
            raise ValueError("CORROBORATION_SELF_REFERENCE")
        verify_hash(self, "EXTRACTION_HASH_MISMATCH")
        return self


class ExtractionView(DocumentModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    extraction: ExtractionRevision
    quote: Annotated[str, Field(max_length=MAX_QUOTE_CHARS)] | None
    value: Annotated[str, Field(max_length=1000)] | None

    @model_validator(mode="after")
    def bound(self) -> Self:
        if (self.quote is None) != (self.value is None):
            raise ValueError("EXTRACTION_CONTENT_INCONSISTENT")
        if self.quote is not None and (
            canonical_json_hash(self.quote) != self.extraction.locator.quote_sha256
            or canonical_json_hash(self.value) != self.extraction.value_sha256
        ):
            raise ValueError("EXTRACTION_CONTENT_HASH_MISMATCH")
        return self


class ExtractionPage(DocumentModel):
    items: Annotated[list[ExtractionView], Field(max_length=50)]
    next_cursor: str | None


class DocumentOperation(DocumentModel):
    """Committed receipt for one idempotent document, KYB or ownership command."""

    action: Annotated[str, Field(min_length=1, max_length=200)]
    resource_type: Literal["document", "extraction", "kyb_template", "kyb_request", "ownership"]
    resource_id: Identifier
    revision: Annotated[int, Field(ge=1)]


class DocumentServiceConfiguration(DocumentModel):
    """Honest capability disclosure for clients; nothing here is a success claim."""

    storage_configured: bool
    scanner_configured: bool
    portal_configured: bool
    email_delivery: Literal["not_configured"] = "not_configured"
    max_upload_bytes: int = MAX_DOCUMENT_BYTES
    accepted_media_types: list[MediaType] = ["application/pdf", "image/png", "image/jpeg"]
    max_pages: int = MAX_PAGES


class DocumentWorkPoll(DocumentModel):
    limit: Annotated[int, Field(ge=1, le=10)] = 10
    cursor: Annotated[str, Field(max_length=400)] = ""


class DocumentWorkTicket(DocumentModel):
    subject_id: Identifier
    step: WorkStep
    attempt: Annotated[int, Field(ge=1, le=20)]


class DocumentWorkTicketPage(DocumentModel):
    items: Annotated[list[DocumentWorkTicket], Field(max_length=10)]
    next_cursor: str


class DocumentWorkReceipt(DocumentModel):
    subject_id: Identifier
    step: WorkStep
    state: Annotated[str, Field(min_length=1, max_length=40)]


class DocumentClaim(DocumentModel):
    """P05-issued lease for exactly one processing step; internal only."""

    subject_id: Identifier
    tenant_id: Identifier
    step: WorkStep
    attempt: Annotated[int, Field(ge=1, le=20)]
    lease_token: Identifier
    lease_until: datetime
    media_type: MediaType
    object: StoredObject


class ScanOutcome(DocumentModel):
    outcome: Literal["clean", "infected", "unavailable"]
    engine: Annotated[str, Field(max_length=200)] = ""
    signature: Annotated[str, Field(max_length=200)] = ""
    reason_code: Code = ""
    retryable: bool = False

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (self.outcome == "infected") != bool(self.signature):
            raise ValueError("SCAN_SIGNATURE_INCONSISTENT")
        if (self.outcome == "unavailable") != bool(self.reason_code):
            raise ValueError("SCAN_REASON_INCONSISTENT")
        return self


class ExtractedPage(DocumentModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    page_number: Annotated[int, Field(ge=1, le=MAX_PAGES)]
    text: Annotated[str, Field(max_length=MAX_PAGE_CHARS)]
    truncated: bool


class ExtractionOutcome(DocumentModel):
    status: Literal["completed", "no_text_layer", "failed"]
    page_count: Annotated[int, Field(ge=0, le=MAX_PAGES)] = 0
    pages: Annotated[list[ExtractedPage], Field(max_length=MAX_PAGES)] = []
    reason_code: Code = ""

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.status == "failed":
            if not self.reason_code or self.pages:
                raise ValueError("EXTRACTION_OUTCOME_INCONSISTENT")
            return self
        numbers = [page.page_number for page in self.pages]
        if self.page_count < 1 or numbers != list(range(1, self.page_count + 1)):
            raise ValueError("EXTRACTION_OUTCOME_INCONSISTENT")
        if (self.status == "no_text_layer") != (not any(page.text for page in self.pages)):
            raise ValueError("EXTRACTION_OUTCOME_INCONSISTENT")
        return self


class PurgeOutcome(DocumentModel):
    deleted: bool
    reason_code: Code = ""


def pages_digest(pages: list[tuple[int, str, bool]]) -> str:
    """Hash of (page number, page-text hash, truncated) triples in page order."""
    return canonical_json_hash(
        [[number, canonical_json_hash(text), truncated] for number, text, truncated in pages]
    )


__all__ = [
    "MAX_DOCUMENT_BYTES",
    "MAX_PAGES",
    "MAX_PAGE_CHARS",
    "MAX_QUOTE_CHARS",
    "MEDIA_EXTENSIONS",
    "CorrectExtraction",
    "CorrectionValue",
    "CorroborationLink",
    "DeleteDocument",
    "DeletionReceipt",
    "DocumentClaim",
    "DocumentHistory",
    "DocumentOperation",
    "DocumentPage",
    "DocumentRevision",
    "DocumentServiceConfiguration",
    "DocumentView",
    "DocumentWorkPoll",
    "DocumentWorkReceipt",
    "DocumentWorkTicket",
    "DocumentWorkTicketPage",
    "ExtractedPage",
    "ExtractionOutcome",
    "ExtractionPage",
    "ExtractionRevision",
    "ExtractionSummary",
    "ExtractionView",
    "PageLocator",
    "PageText",
    "PurgeOutcome",
    "RecordExtraction",
    "RescanDocument",
    "ReviewExtraction",
    "ScanOutcome",
    "ScanResult",
    "StoredObject",
    "pages_digest",
    "verify_hash",
]
