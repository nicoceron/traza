"""Retained report views and explicitly selected-field derivatives; frozen R1 stays intact."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import JsonValue, canonical_json_hash

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
FieldId = Annotated[
    str,
    Field(
        pattern=(
            r"^(?:scope\.[a-z_]+|decision|owner|note|checks|tasks|qualification|shortlist|"
            r"commercial_assessments|relationship_assertions|renewal_reviews|evidence:[A-Za-z0-9._:-]+)$"
        ),
        max_length=200,
    ),
]


class ReportViewModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RetainedReportBinding(ReportViewModel):
    tenant_id: Identifier
    case_id: Identifier
    case_revision: Annotated[int, Field(ge=1)]
    work_sha256: Digest
    report_id: Identifier
    report_version: Annotated[int, Field(ge=0)]
    input_sha256: Digest
    template_code: str
    template_version: Annotated[int, Field(ge=1)]
    template_sha256: Digest
    cutoff: AwareDatetime


class ReportField(ReportViewModel):
    field_id: FieldId
    label: Annotated[str, Field(min_length=1, max_length=300)]
    value: JsonValue
    context: Annotated[str, Field(min_length=1, max_length=500)]


class RetainedReportView(ReportViewModel):
    schema_version: Literal["retained-report-view/1"] = "retained-report-view/1"
    binding: RetainedReportBinding
    title: str
    author: str
    reviewer: str | None
    caveats: list[str]
    fields: Annotated[list[ReportField], Field(max_length=100)]
    derivative: bool
    parent_report_id: Identifier | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if len({field.field_id for field in self.fields}) != len(self.fields):
            raise ValueError("REPORT_FIELD_DUPLICATE")
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("REPORT_VIEW_HASH_INVALID")
        return self


class SelectReportFields(ReportViewModel):
    parent_version: Annotated[int, Field(ge=0)]
    parent_input_sha256: Digest
    field_ids: Annotated[list[FieldId], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def selected(self) -> Self:
        if self.field_ids != sorted(set(self.field_ids)):
            raise ValueError("REPORT_FIELD_SELECTION_MUST_BE_SORTED_UNIQUE")
        return self


class RedactionPreview(ReportViewModel):
    schema_version: Literal["report-redaction-preview/1"] = "report-redaction-preview/1"
    parent: RetainedReportBinding
    fields: Annotated[list[ReportField], Field(min_length=1, max_length=100)]
    omitted_fields: Annotated[int, Field(ge=0)]
    policy_sha256: Digest
    mandatory_caveats: list[str]
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("REPORT_REDACTION_PREVIEW_HASH_INVALID")
        return self


class CreateReportDerivative(SelectReportFields):
    preview_sha256: Digest


class ReportDerivative(ReportViewModel):
    schema_version: Literal["report-derivative/1"] = "report-derivative/1"
    report_id: Identifier
    parent: RetainedReportBinding
    field_ids: list[FieldId]
    policy_sha256: Digest
    preview_sha256: Digest
    created_by: Identifier
    created_at: AwareDatetime
    operation_key_sha256: Digest
    request_sha256: Digest
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("REPORT_DERIVATIVE_HASH_INVALID")
        return self


def redaction_policy_hash(field_ids):
    return canonical_json_hash(
        {"schema_version": "report-redaction-policy/1", "field_ids": field_ids}
    )


def derivative_request_hash(case_id, report_id, body):
    return canonical_json_hash(
        {
            "action": "report_derivative",
            "case_id": case_id,
            "parent_report_id": report_id,
            "body": body.model_dump(mode="json"),
        }
    )
