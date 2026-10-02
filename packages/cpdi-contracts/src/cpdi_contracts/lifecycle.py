"""Private retention controls and deliberately scoped, revocable report sharing."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr


class LifecycleModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Hold(LifecycleModel):
    hold_id: str
    reason: str
    created_by: str
    created_at: AwareDatetime
    released_by: str | None = None
    released_at: AwareDatetime | None = None
    release_reason: str | None = None


class CaseLifecycle(LifecycleModel):
    case_id: str
    tenant_id: str
    version: int = Field(ge=0)
    access: Literal["active", "restricted"] = "active"
    retain_until: AwareDatetime | None = None
    reason: str = ""
    holds: list[Hold] = Field(default_factory=list)
    holds_history_truncated: bool = False
    updated_by: str | None = None
    updated_at: AwareDatetime | None = None


class LifecycleCommand(LifecycleModel):
    expected_version: int = Field(ge=0)
    access: Literal["active", "restricted"]
    retain_until: AwareDatetime | None
    reason: str = Field(min_length=10, max_length=2000)


class HoldCommand(LifecycleModel):
    expected_version: int = Field(ge=0)
    reason: str = Field(min_length=10, max_length=2000)


class OffboardWorkspace(LifecycleModel):
    confirm_tenant_id: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=10, max_length=2000)


class RetentionObject(LifecycleModel):
    report_id: str
    artifact_kind: str
    object_key: str
    sha256: str
    size_bytes: int
    owner: Literal["P03"] = "P03"


class RetentionPlan(LifecycleModel):
    case_id: str
    tenant_id: str
    lifecycle_version: int
    generated_at: AwareDatetime
    eligible_for_review: bool
    blockers: list[str]
    managed_objects: list[RetentionObject]
    retained_record_counts: dict[str, int]
    required_follow_up: list[str]
    physical_deletion_enabled: Literal[False] = False
    sha256: str


ShareKind = Literal["pdf", "html"]


class CreateReportShare(LifecycleModel):
    report_id: str = Field(min_length=1, max_length=160)
    expected_case_revision: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=160)
    audience: str = Field(min_length=3, max_length=500)
    rationale: str = Field(min_length=10, max_length=2000)
    artifact_kinds: list[ShareKind] = Field(min_length=1, max_length=2)
    expires_in_hours: int = Field(default=24, ge=1, le=168)
    full_report_acknowledged: Literal[True]
    expected_report_version: int | None = Field(default=None, ge=0)
    expected_derivative_sha256: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")


class SharedArtifact(LifecycleModel):
    kind: ShareKind
    sha256: str
    size_bytes: int


class ShareDerivative(LifecycleModel):
    derivative_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    parent_input_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    policy_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    field_count: int = Field(ge=1, le=100)


class ReportShare(LifecycleModel):
    share_id: str
    tenant_id: str
    case_id: str
    report_id: str
    case_revision: int
    report_version: int
    title: str
    audience: str
    rationale: str
    artifacts: list[SharedArtifact]
    created_by: str
    created_at: AwareDatetime
    expires_at: AwareDatetime
    revoked_at: AwareDatetime | None = None
    derivative: ShareDerivative | None = None


class ShareSecretOnce(LifecycleModel):
    share: ReportShare
    token: SecretStr


class RevokeShare(LifecycleModel):
    reason: str = Field(min_length=10, max_length=2000)


class ExchangeShare(LifecycleModel):
    token: SecretStr


class SharedReportView(LifecycleModel):
    derivative: ShareDerivative | None = None
    title: str
    case_revision: int
    report_version: int
    artifacts: list[SharedArtifact]
    expires_at: AwareDatetime
    offline_copy_notice: str = (
        "Downloaded copies cannot be recalled when this link expires or is revoked."
    )
