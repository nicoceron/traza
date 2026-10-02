"""Customer-safe service status, failed operations and tenant-private support requests."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.geo_capabilities import GeoCapabilityId

Identifier = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
TraceIdentifier = Annotated[
    str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
SafeCode = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{1,119}$")]
Message = Annotated[str, Field(min_length=3, max_length=4000)]

SupportCategory = Literal["service_error", "data_question", "access", "usage", "other"]
SupportState = Literal["open", "in_progress", "waiting_on_customer", "resolved", "closed"]
ComponentStatus = Literal["operational", "degraded", "disabled", "unavailable"]


class SupportModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SubmitSupportRequest(SupportModel):
    """A request names the exact trace and/or case; free text is never a credential."""

    category: SupportCategory
    summary: Annotated[str, Field(min_length=3, max_length=200)]
    description: Annotated[str, Field(min_length=10, max_length=4000)]
    trace_id: TraceIdentifier | None = None
    case_id: Identifier | None = None
    feedback_id: Identifier | None = None

    @model_validator(mode="after")
    def binding(self) -> Self:
        if self.trace_id is None and self.case_id is None:
            raise ValueError("SUPPORT_BINDING_REQUIRED")
        if self.feedback_id is not None and self.case_id is None:
            raise ValueError("SUPPORT_FEEDBACK_REQUIRES_CASE")
        return self


class RespondSupportRequest(SupportModel):
    """Operator triage; it never changes a case, evidence, feedback or source."""

    expected_revision: Annotated[int, Field(ge=1)]
    status: SupportState
    message: Message


class AddSupportInformation(SupportModel):
    expected_revision: Annotated[int, Field(ge=1)]
    message: Message


class TraceBinding(SupportModel):
    """Whether the reported trace matches a retained record of this workspace."""

    trace_id: TraceIdentifier
    status: Literal["workspace_record", "reported_only"]
    record_kinds: Annotated[
        list[Literal["usage_attempt", "request_failure", "audit_event"]], Field(max_length=3)
    ]

    @model_validator(mode="after")
    def evidence(self) -> Self:
        if (self.status == "workspace_record") != bool(self.record_kinds):
            raise ValueError("SUPPORT_TRACE_BINDING")
        return self


class CaseBinding(SupportModel):
    case_id: Identifier
    revision: Annotated[int, Field(ge=1)] | None
    sha256: Digest | None


class FeedbackBinding(SupportModel):
    feedback_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    sha256: Digest


class SupportEntry(SupportModel):
    kind: Literal["submission", "operator_response", "requester_information"]
    author_id: Identifier
    message: Message


class SupportRequestRevision(SupportModel):
    schema_version: Literal["support-request/1"] = "support-request/1"
    request_id: Identifier
    tenant_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    submission: SubmitSupportRequest
    trace_binding: TraceBinding | None
    case_binding: CaseBinding | None
    feedback_binding: FeedbackBinding | None
    status: SupportState
    entry: SupportEntry
    submitted_by: Identifier
    updated_by: Identifier
    updated_at: AwareDatetime
    previous_sha256: Digest | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if (self.submission.trace_id is None) != (self.trace_binding is None) or (
            self.trace_binding and self.trace_binding.trace_id != self.submission.trace_id
        ):
            raise ValueError("SUPPORT_TRACE_BINDING")
        if (self.submission.case_id is None) != (self.case_binding is None):
            raise ValueError("SUPPORT_CASE_BINDING")
        if (self.submission.feedback_id is None) != (self.feedback_binding is None):
            raise ValueError("SUPPORT_FEEDBACK_BINDING")
        if (self.revision == 1) != (self.entry.kind == "submission"):
            raise ValueError("SUPPORT_ENTRY_BINDING")
        if (self.revision == 1) != (self.previous_sha256 is None):
            raise ValueError("SUPPORT_CHAIN_BINDING")
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("SUPPORT_HASH_MISMATCH")
        return self


class SupportRequestPage(SupportModel):
    items: Annotated[list[SupportRequestRevision], Field(max_length=50)]
    next_cursor: str | None


class FailedOperation(SupportModel):
    """A retained failure receipt; the operation label is a route template, never a URL."""

    source: Literal["request", "run_attempt"]
    trace_id: TraceIdentifier
    occurred_at: AwareDatetime
    operation: Annotated[str, Field(min_length=1, max_length=200)]
    status_code: Annotated[int, Field(ge=400, le=599)] | None
    outcome: Literal["failed", "partial", "cancelled", "interrupted", "refused"] | None
    error_code: SafeCode | None
    case_id: Identifier | None
    principal_id: Identifier


class FailedOperationPage(SupportModel):
    items: Annotated[list[FailedOperation], Field(max_length=50)]
    next_cursor: str | None


class ServiceComponent(SupportModel):
    key: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")] | GeoCapabilityId
    label: Annotated[str, Field(min_length=3, max_length=120)]
    status: ComponentStatus
    checked_at: AwareDatetime
    explanation: Annotated[str, Field(min_length=3, max_length=300)]


class ServiceStatus(SupportModel):
    """Derived from readiness checks; excludes hosts, paths, versions and stack traces."""

    schema_version: Literal["service-status/1"] = "service-status/1"
    ready: bool
    checked_at: AwareDatetime
    components: Annotated[list[ServiceComponent], Field(max_length=40)]
    unlisted_unavailable: Annotated[int, Field(ge=0, le=100)]
