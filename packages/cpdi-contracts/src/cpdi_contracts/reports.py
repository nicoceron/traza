"""Report input, claim, artifact, and template models.

All models use Pydantic v2 with ``extra="forbid"`` and ``frozen=True``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from cpdi_contracts.evidence import EvidenceReference
from cpdi_contracts.ids import HashRef, ObjectRef, QueryExecutionId, ReportId, RevisionId

# ---------------------------------------------------------------------------
# Report request
# ---------------------------------------------------------------------------


class ReportRequest(BaseModel):
    """A request to generate a report from a template."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    report_id: ReportId
    template_code: str
    template_version: int = Field(ge=1)
    tenant_id: str
    requested_by: str
    locale: str = "es-CO"
    parameters: dict[str, Any]
    idempotency_key: str


# ---------------------------------------------------------------------------
# Report claim
# ---------------------------------------------------------------------------


class Claim(BaseModel):
    """A single claim within a report input.

    Corresponds to ``ReportClaim`` in the spec.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    claim_id: str
    claim_type: Literal["source_fact", "metric", "inference", "limitation"]
    text: str
    evidence: list[EvidenceReference]
    query_execution_id: QueryExecutionId | None
    verified: bool
    verification_codes: list[str]


# ---------------------------------------------------------------------------
# Report input
# ---------------------------------------------------------------------------


class ReportInput(BaseModel):
    """The frozen input to a report render, pinning all source references."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["1.0"] = "1.0"
    report_id: ReportId
    template_code: str
    template_version: int = Field(ge=1)
    template_hash: HashRef
    generated_for: dict[str, Any]
    claims: list[Claim]
    sections: list[dict[str, Any]]
    caveats: list[str]
    source_revision_ids: list[RevisionId]
    author: str
    reviewer: str | None
    generated_at: datetime


# ---------------------------------------------------------------------------
# Report artifact
# ---------------------------------------------------------------------------


class ReportArtifact(BaseModel):
    """An immutable artifact produced by report rendering."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["input_json", "html", "pdf", "evidence_json"]
    object: ObjectRef
    artifact_hash: HashRef


# ---------------------------------------------------------------------------
# Report result
# ---------------------------------------------------------------------------


class ReportResult(BaseModel):
    """The result of a report generation run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    report_id: ReportId
    status: Literal["draft", "failed", "ready_for_review", "released"]
    input_hash: HashRef
    artifacts: list[ReportArtifact]
    warnings: list[str]
    completed_at: datetime


# ---------------------------------------------------------------------------
# Report template
# ---------------------------------------------------------------------------


class ReportTemplate(BaseModel):
    """A frozen report template definition registered in the template registry."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    template_code: str
    version: int = Field(ge=1)
    display_name: str
    description: str
    owner_package_id: str
    required_parameters: list[str]
    section_codes: list[str]
    jinja_template_hash: HashRef
    default_locale: str = "es-CO"
