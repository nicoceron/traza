"""Versioned conditional KYB templates, counterparty requests and submission receipts.

A template states what a customer asks a counterparty to declare. Conditions use a
closed equality/membership model over the case context; no expression language is
evaluated. A request freezes the resolved requirements, notices and template hash,
so later template edits never rewrite what was requested or submitted. Delivery is a
capability link that the analyst hands over through an authorized channel; CPDI does
not send e-mail and never reports a delivery it did not perform.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    model_validator,
)

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.documents import MediaType, verify_hash
from cpdi_contracts.ownership import OwnershipTable

Identifier = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Label = Annotated[str, Field(min_length=1, max_length=200)]
Reason = Annotated[str, Field(min_length=10, max_length=2000)]
ContextValue = Annotated[str, Field(min_length=1, max_length=300)]
ContextField = Literal["relationship", "jurisdiction", "activity"]
FieldKind = Literal["text", "long_text", "date", "number", "choice", "identifier"]


class KybModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


def normalize_context(value: str) -> str:
    """Compare declared context by meaning-preserving normalization only.

    NFKC, case folding and whitespace collapse; accents are preserved so distinct
    words never compare equal by accident.
    """
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


class Condition(KybModel):
    field: ContextField
    operator: Literal["equals", "in"]
    values: Annotated[list[ContextValue], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def closed(self) -> Self:
        if self.operator == "equals" and len(self.values) != 1:
            raise ValueError("CONDITION_EQUALS_SINGLE_VALUE")
        normalized = [normalize_context(value) for value in self.values]
        if len(set(normalized)) != len(normalized) or not all(normalized):
            raise ValueError("CONDITION_VALUES_DUPLICATE")
        return self


class RequestContext(KybModel):
    """Declared case context copied from the exact case revision at request time."""

    relationship: Annotated[str, Field(max_length=300)] = ""
    jurisdiction: Annotated[str, Field(min_length=2, max_length=100)]
    activity: Annotated[str, Field(max_length=300)] = ""


def condition_holds(condition: Condition, context: RequestContext) -> bool:
    actual = normalize_context(getattr(context, condition.field))
    return bool(actual) and actual in {normalize_context(value) for value in condition.values}


def applies(conditions: list[Condition], context: RequestContext) -> bool:
    """All conditions must hold; an empty list always applies."""
    return all(condition_holds(item, context) for item in conditions)


class TemplateField(KybModel):
    field_id: Key
    label: Label
    help: Annotated[str, Field(max_length=500)] = ""
    kind: FieldKind = "text"
    required: bool = True
    choices: Annotated[list[Label], Field(max_length=30)] = []
    max_length: Annotated[int, Field(ge=1, le=4000)] = 500
    when: Annotated[list[Condition], Field(max_length=5)] = []

    @model_validator(mode="after")
    def choices_bound(self) -> Self:
        if (self.kind == "choice") != bool(self.choices):
            raise ValueError("TEMPLATE_CHOICES_INVALID")
        if len(set(self.choices)) != len(self.choices):
            raise ValueError("TEMPLATE_CHOICES_INVALID")
        return self


class TemplateDocument(KybModel):
    document_key: Key
    label: Label
    description: Annotated[str, Field(max_length=500)] = ""
    required: bool = True
    accepted_media_types: Annotated[list[MediaType], Field(min_length=1, max_length=3)] = [
        "application/pdf"
    ]
    max_files: Annotated[int, Field(ge=1, le=5)] = 1
    when: Annotated[list[Condition], Field(max_length=5)] = []

    @model_validator(mode="after")
    def unique_types(self) -> Self:
        if len(set(self.accepted_media_types)) != len(self.accepted_media_types):
            raise ValueError("TEMPLATE_MEDIA_TYPES_DUPLICATE")
        return self


class TemplateContent(KybModel):
    name: Annotated[str, Field(min_length=3, max_length=200)]
    purpose_notice: Annotated[str, Field(min_length=20, max_length=4000)]
    retention_notice: Annotated[str, Field(min_length=20, max_length=2000)]
    attestation_text: Annotated[str, Field(min_length=20, max_length=2000)]
    fields: Annotated[list[TemplateField], Field(max_length=40)] = []
    documents: Annotated[list[TemplateDocument], Field(max_length=20)] = []
    request_ownership: bool = False
    request_validity_days: Annotated[int, Field(ge=1, le=30)] = 14
    valid_until: date | None = None
    change_reason: Reason

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if not (self.fields or self.documents or self.request_ownership):
            raise ValueError("TEMPLATE_EMPTY")
        if len({f.field_id for f in self.fields}) != len(self.fields):
            raise ValueError("TEMPLATE_FIELD_DUPLICATE")
        if len({d.document_key for d in self.documents}) != len(self.documents):
            raise ValueError("TEMPLATE_DOCUMENT_DUPLICATE")
        return self


class TemplateRevision(KybModel):
    schema_version: Literal["kyb-template/1"] = "kyb-template/1"
    tenant_id: Identifier
    template_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    status: Literal["draft", "published"]
    content: TemplateContent
    updated_by: Identifier
    updated_at: AwareDatetime
    previous_sha256: Digest | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        verify_hash(self, "TEMPLATE_HASH_MISMATCH")
        return self


class TemplatePage(KybModel):
    items: Annotated[list[TemplateRevision], Field(max_length=50)]
    next_cursor: str | None


class UpdateTemplateDraft(KybModel):
    expected_revision: Annotated[int, Field(ge=1)]
    content: TemplateContent


class PublishTemplate(KybModel):
    expected_revision: Annotated[int, Field(ge=1)]
    content_sha256: Digest


class ResolvedField(KybModel):
    field_id: Key
    label: Label
    help: Annotated[str, Field(max_length=500)] = ""
    kind: FieldKind
    required: bool
    choices: Annotated[list[Label], Field(max_length=30)] = []
    max_length: Annotated[int, Field(ge=1, le=4000)]


class ResolvedDocument(KybModel):
    document_key: Key
    label: Label
    description: Annotated[str, Field(max_length=500)] = ""
    required: bool
    accepted_media_types: Annotated[list[MediaType], Field(min_length=1, max_length=3)]
    max_files: Annotated[int, Field(ge=1, le=5)]


class ResolvedRequirements(KybModel):
    fields: Annotated[list[ResolvedField], Field(max_length=40)]
    documents: Annotated[list[ResolvedDocument], Field(max_length=20)]
    request_ownership: bool
    excluded_field_ids: Annotated[list[Key], Field(max_length=40)] = []
    excluded_document_keys: Annotated[list[Key], Field(max_length=20)] = []


def resolve_requirements(content: TemplateContent, context: RequestContext) -> ResolvedRequirements:
    """Deterministically apply closed conditions to one declared case context."""
    fields = [f for f in content.fields if applies(f.when, context)]
    documents = [d for d in content.documents if applies(d.when, context)]
    return ResolvedRequirements(
        fields=[ResolvedField(**f.model_dump(exclude={"when"}, mode="json")) for f in fields],
        documents=[
            ResolvedDocument(**d.model_dump(exclude={"when"}, mode="json")) for d in documents
        ],
        request_ownership=content.request_ownership,
        excluded_field_ids=[f.field_id for f in content.fields if not applies(f.when, context)],
        excluded_document_keys=[
            d.document_key for d in content.documents if not applies(d.when, context)
        ],
    )


class TemplatePreview(KybModel):
    content: TemplateContent
    context: RequestContext


class Recipient(KybModel):
    name: Annotated[str, Field(min_length=2, max_length=200)]
    organization: Annotated[str, Field(min_length=2, max_length=200)]
    email: (
        Annotated[
            str, Field(max_length=254, pattern=r"^[^@\s<>]{1,64}@[^@\s<>]{1,189}\.[^@\s<>]{2,63}$")
        ]
        | None
    ) = None


class CreateKybRequest(KybModel):
    case_id: Identifier
    expected_case_revision: Annotated[int, Field(ge=1)]
    template_id: Identifier
    template_revision: Annotated[int, Field(ge=1)]
    template_sha256: Digest
    recipient: Recipient
    purpose: Annotated[str, Field(min_length=10, max_length=1000)]
    expires_in_days: Annotated[int, Field(ge=1, le=30)]


RequestStatus = Literal["issued", "opened", "submitted", "revoked"]


class KybRequestRevision(KybModel):
    """Immutable request state with issue, open, submission and revocation receipts."""

    schema_version: Literal["kyb-request/1"] = "kyb-request/1"
    tenant_id: Identifier
    request_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    case_id: Identifier
    case_revision: Annotated[int, Field(ge=1)]
    task_id: Identifier
    template_id: Identifier
    template_revision: Annotated[int, Field(ge=1)]
    template_sha256: Digest
    template_name: Annotated[str, Field(min_length=3, max_length=200)]
    purpose_notice: Annotated[str, Field(min_length=20, max_length=4000)]
    retention_notice: Annotated[str, Field(min_length=20, max_length=2000)]
    attestation_text: Annotated[str, Field(min_length=20, max_length=2000)]
    context: RequestContext
    requirements: ResolvedRequirements
    recipient: Recipient
    purpose: Annotated[str, Field(min_length=10, max_length=1000)]
    delivery: Literal["manual_capability_link"] = "manual_capability_link"
    email_delivery: Literal["not_configured"] = "not_configured"
    status: RequestStatus
    expires_at: AwareDatetime
    issued_by: Identifier
    issued_at: AwareDatetime
    first_opened_at: AwareDatetime | None = None
    last_opened_at: AwareDatetime | None = None
    open_count: Annotated[int, Field(ge=0)] = 0
    submitted_at: AwareDatetime | None = None
    receipt_id: Identifier | None = None
    submission_sha256: Digest | None = None
    revoked_by: Identifier | None = None
    revoked_at: AwareDatetime | None = None
    revocation_reason: Annotated[str, Field(max_length=2000)] = ""
    updated_by: Annotated[str, Field(min_length=1, max_length=200)]
    updated_at: AwareDatetime
    previous_sha256: Digest | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        submitted = self.status == "submitted"
        if submitted != all((self.submitted_at, self.receipt_id, self.submission_sha256)):
            raise ValueError("REQUEST_SUBMISSION_INCONSISTENT")
        revoked = self.status == "revoked"
        if revoked != all((self.revoked_by, self.revoked_at, self.revocation_reason)):
            raise ValueError("REQUEST_REVOCATION_INCONSISTENT")
        if (self.status == "opened" or submitted) and self.first_opened_at is None:
            raise ValueError("REQUEST_OPEN_RECEIPT_REQUIRED")
        if (self.first_opened_at is None) != (self.open_count == 0):
            raise ValueError("REQUEST_OPEN_RECEIPT_REQUIRED")
        if self.expires_at <= self.issued_at:
            raise ValueError("REQUEST_EXPIRY_INVALID")
        verify_hash(self, "REQUEST_HASH_MISMATCH")
        return self


class KybRequestView(KybModel):
    request: KybRequestRevision
    effective_status: Literal["issued", "opened", "submitted", "revoked", "expired"]


class KybRequestPage(KybModel):
    items: Annotated[list[KybRequestView], Field(max_length=50)]
    next_cursor: str | None


class KybRequestIssued(KybModel):
    """Secret shown once. Lost links are revoked and replaced, never re-displayed."""

    request: KybRequestRevision
    link: SecretStr
    case_revision: Annotated[int, Field(ge=1)]


class RevokeKybRequest(KybModel):
    expected_revision: Annotated[int, Field(ge=1)]
    reason: Reason


class ExchangeKybToken(KybModel):
    token: SecretStr


class DraftContent(KybModel):
    values: Annotated[dict[Key, Annotated[str, Field(max_length=4000)]], Field(max_length=40)] = {}
    ownership: OwnershipTable = OwnershipTable()
    ownership_as_of: date | None = None


class SaveDraft(KybModel):
    expected_version: Annotated[int, Field(ge=0)]
    content: DraftContent


class PortalDocument(KybModel):
    document_id: Identifier
    requirement_key: Key
    media_type: MediaType
    size_bytes: Annotated[int, Field(ge=1)]
    object_sha256: Digest
    display_name: Annotated[str, Field(min_length=1, max_length=200)] | None
    state: Literal["received", "scanning", "clean", "infected", "scan_unavailable", "removed"]
    uploaded_at: AwareDatetime


class Attestation(KybModel):
    signer_name: Annotated[str, Field(min_length=3, max_length=200)]
    signer_role: Annotated[str, Field(min_length=2, max_length=200)]
    accepted: Literal[True]


class SubmitKybRequest(KybModel):
    expected_draft_version: Annotated[int, Field(ge=1)]
    draft_sha256: Digest
    attestation: Attestation


class SubmittedDocument(KybModel):
    requirement_key: Key
    document_id: Identifier
    object_sha256: Digest
    media_type: MediaType
    size_bytes: Annotated[int, Field(ge=1)]


class SubmissionReceipt(KybModel):
    """Immutable attested submission. A declaration, never an official registry fact."""

    schema_version: Literal["kyb-submission/1"] = "kyb-submission/1"
    receipt_id: Identifier
    tenant_id: Identifier
    request_id: Identifier
    case_id: Identifier
    request_sha256: Digest
    template_sha256: Digest
    provenance: Literal["counterparty_declaration"] = "counterparty_declaration"
    values: Annotated[dict[Key, Annotated[str, Field(max_length=4000)]], Field(max_length=40)]
    documents: Annotated[list[SubmittedDocument], Field(max_length=100)]
    ownership: OwnershipTable | None
    ownership_as_of: date | None
    signer_name: Annotated[str, Field(min_length=3, max_length=200)]
    signer_role: Annotated[str, Field(min_length=2, max_length=200)]
    attestation_sha256: Digest
    draft_sha256: Digest
    submitted_at: AwareDatetime
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        verify_hash(self, "SUBMISSION_HASH_MISMATCH")
        return self


class PortalView(KybModel):
    """Exactly what one capability holder may see: its own request and draft."""

    request_id: Identifier
    recipient_name: Annotated[str, Field(min_length=2, max_length=200)]
    recipient_organization: Annotated[str, Field(min_length=2, max_length=200)]
    template_name: Annotated[str, Field(min_length=3, max_length=200)]
    purpose: Annotated[str, Field(min_length=10, max_length=1000)]
    purpose_notice: Annotated[str, Field(min_length=20, max_length=4000)]
    retention_notice: Annotated[str, Field(min_length=20, max_length=2000)]
    attestation_text: Annotated[str, Field(min_length=20, max_length=2000)]
    requirements: ResolvedRequirements
    status: Literal["open", "submitted"]
    expires_at: AwareDatetime
    session_expires_at: AwareDatetime
    draft_version: Annotated[int, Field(ge=0)]
    draft_sha256: Digest
    draft: DraftContent
    documents: Annotated[list[PortalDocument], Field(max_length=100)]
    receipt: SubmissionReceipt | None = None
    scanner_configured: bool


def draft_digest(content: DraftContent) -> str:
    return canonical_json_hash(content.model_dump(mode="json"))


_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def field_problems(requirements: ResolvedRequirements, values: dict[str, str]) -> list[str]:
    """Return stable problem codes per field; empty means the values are submittable."""
    known = {field.field_id: field for field in requirements.fields}
    problems = [f"{key}:FIELD_NOT_REQUESTED" for key in sorted(set(values) - set(known))]
    for field in requirements.fields:
        value = values.get(field.field_id, "").strip()
        if not value:
            if field.required:
                problems.append(f"{field.field_id}:FIELD_REQUIRED")
            continue
        if len(value) > field.max_length:
            problems.append(f"{field.field_id}:FIELD_TOO_LONG")
        elif field.kind == "choice" and value not in field.choices:
            problems.append(f"{field.field_id}:FIELD_CHOICE_INVALID")
        elif field.kind == "date":
            try:
                if not _DATE.fullmatch(value):
                    raise ValueError
                date.fromisoformat(value)
            except ValueError:
                problems.append(f"{field.field_id}:FIELD_DATE_INVALID")
        elif field.kind == "number":
            try:
                number = Decimal(value.replace(",", "."))
                if not number.is_finite() or not re.fullmatch(r"-?\d+(?:[.,]\d+)?", value):
                    raise InvalidOperation
            except InvalidOperation:
                problems.append(f"{field.field_id}:FIELD_NUMBER_INVALID")
        elif field.kind in {"text", "identifier"} and "\n" in value:
            problems.append(f"{field.field_id}:FIELD_SINGLE_LINE")
    return problems


__all__ = [
    "Attestation",
    "Condition",
    "CreateKybRequest",
    "DraftContent",
    "ExchangeKybToken",
    "KybRequestIssued",
    "KybRequestPage",
    "KybRequestRevision",
    "KybRequestView",
    "PortalDocument",
    "PortalView",
    "PublishTemplate",
    "Recipient",
    "RequestContext",
    "ResolvedDocument",
    "ResolvedField",
    "ResolvedRequirements",
    "RevokeKybRequest",
    "SaveDraft",
    "SubmissionReceipt",
    "SubmitKybRequest",
    "SubmittedDocument",
    "TemplateContent",
    "TemplateDocument",
    "TemplateField",
    "TemplatePage",
    "TemplatePreview",
    "TemplateRevision",
    "UpdateTemplateDraft",
    "applies",
    "condition_holds",
    "draft_digest",
    "field_problems",
    "normalize_context",
    "resolve_requirements",
]
