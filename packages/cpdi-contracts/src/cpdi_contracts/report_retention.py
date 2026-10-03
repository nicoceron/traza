"""Exact report-family artifact removal; historical report/work bytes stay retained."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import ReportArtifact, canonical_json_hash
from cpdi_contracts.report_views import Digest, Identifier


class RetentionModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RetainedReportObjects(RetentionModel):
    report_id: Identifier
    report_version: Annotated[int, Field(ge=0)]
    report_state_sha256: Digest
    request_sha256: Digest
    case_revision: Annotated[int, Field(ge=1)]
    work_sha256: Digest
    derivative_sha256: Digest | None
    parent_report_id: Identifier | None
    artifacts: Annotated[list[ReportArtifact], Field(min_length=4, max_length=4)]


class ReportRetentionPlan(RetentionModel):
    schema_version: Literal["report-retention-plan/1"] = "report-retention-plan/1"
    tenant_id: Identifier
    principal_id: Identifier
    case_id: Identifier
    selected_report_id: Identifier
    lifecycle_version: Annotated[int, Field(ge=0)]
    retain_until: AwareDatetime | None
    family: Annotated[list[RetainedReportObjects], Field(min_length=1, max_length=21)]
    shares_sha256: Digest
    holds_sha256: Digest
    artifact_count: Annotated[int, Field(ge=4, le=84)]
    artifact_bytes: Annotated[int, Field(ge=0, le=100_000_000)]
    parent_preserved: bool
    blockers: Annotated[list[str], Field(max_length=20)]
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        ids = [item.report_id for item in self.family]
        if ids != sorted(set(ids)) or self.selected_report_id not in ids:
            raise ValueError("REPORT_RETENTION_FAMILY_BINDING")
        if self.artifact_count != sum(
            len(i.artifacts) for i in self.family
        ) or self.artifact_bytes != sum(
            a.object.size_bytes for i in self.family for a in i.artifacts
        ):
            raise ValueError("REPORT_RETENTION_COUNT_BINDING")
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("REPORT_RETENTION_PLAN_HASH")
        return self


class RetireReportFamily(RetentionModel):
    plan_sha256: Digest
    confirm_report_id: Identifier
    reason: Annotated[str, Field(min_length=10, max_length=1000)]


class ResumeReportRemoval(RetentionModel):
    pass


class ReportRetentionCandidate(RetentionModel):
    report_id: Identifier
    report_version: Annotated[int, Field(ge=0)]
    case_revision: Annotated[int, Field(ge=1)]
    template_code: str
    status: str
    removal_sha256: Digest | None


class ReportRetentionPage(RetentionModel):
    tenant_id: Identifier
    case_id: Identifier
    items: Annotated[list[ReportRetentionCandidate], Field(max_length=50)]
    next_cursor: Identifier | None


class ReportRemovalAdmission(RetentionModel):
    schema_version: Literal["report-removal-admission/1"] = "report-removal-admission/1"
    plan: ReportRetentionPlan
    created_by: Identifier
    created_at: AwareDatetime
    key_sha256: Digest
    request_sha256: Digest
    reason: Annotated[str, Field(min_length=10, max_length=1000)]
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if self.created_by != self.plan.principal_id or self.plan.blockers:
            raise ValueError("REPORT_REMOVAL_ADMISSION_BINDING")
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("REPORT_REMOVAL_ADMISSION_HASH")
        return self


class ReportRemovalOutcome(RetentionModel):
    admission_sha256: Digest
    report_id: Identifier
    artifact_kind: Literal["input_json", "evidence_json", "html", "pdf"]
    object_sha256: Digest
    outcome: Literal["deleted", "already_absent", "failed"]
    safe_code: Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{1,100}$")] | None
    recorded_at: AwareDatetime
    lease_sha256: Digest
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if (self.outcome == "failed") != (self.safe_code is not None):
            raise ValueError("REPORT_REMOVAL_OUTCOME_BINDING")
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("REPORT_REMOVAL_OUTCOME_HASH")
        return self


class ReportRemovalStatus(RetentionModel):
    admission: ReportRemovalAdmission
    completed: bool
    outcomes: Annotated[list[ReportRemovalOutcome], Field(max_length=84)]
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("REPORT_REMOVAL_STATUS_HASH")
        expected = {
            (m.report_id, a.kind): a for m in self.admission.plan.family for a in m.artifacts
        }
        keys = [(o.report_id, o.artifact_kind) for o in self.outcomes]
        if keys != sorted(set(keys)) or any(
            (o.report_id, o.artifact_kind) not in expected
            or o.admission_sha256 != self.admission.sha256
            or o.object_sha256 != expected[(o.report_id, o.artifact_kind)].artifact_hash.hex_digest
            for o in self.outcomes
        ):
            raise ValueError("REPORT_REMOVAL_STATUS_BINDING")
        if self.completed != (
            len(keys) == len(expected) and all(o.outcome != "failed" for o in self.outcomes)
        ):
            raise ValueError("REPORT_REMOVAL_STATUS_COMPLETION")
        return self


def retention_request_hash(report_id, body):
    return canonical_json_hash(
        {"action": "report.retention", "report_id": report_id, "body": body.model_dump(mode="json")}
    )


def sign(model, **body):
    raw = model.model_construct(**body, sha256="").model_dump(mode="json", exclude={"sha256"})
    return model.model_validate({**raw, "sha256": canonical_json_hash(raw)})
