"""Quality rule, assertion, anomaly, quarantine, and review models.

All models use Pydantic v2 with ``extra="forbid"`` and ``frozen=True``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from cpdi_contracts.evidence import EvidenceReference
from cpdi_contracts.ids import (
    AssetId,
    PipelineRunId,
    QualityResultId,
    RevisionId,
    TableContractId,
)

# ---------------------------------------------------------------------------
# Quality rule
# ---------------------------------------------------------------------------


class QualityRule(BaseModel):
    """A frozen quality rule specification.

    Corresponds to ``QualityRuleSpec`` in the spec.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_id: str
    version: int = Field(ge=1)
    owner_package_id: str
    target_contract_id: TableContractId
    mode: Literal["observe", "warn", "block"]
    severity: Literal["info", "low", "medium", "high", "critical"]
    description: str
    parameters: dict[str, Any]


# ---------------------------------------------------------------------------
# Quality result
# ---------------------------------------------------------------------------


class QualityResult(BaseModel):
    """The result of evaluating a single quality rule against a target."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    quality_result_id: QualityResultId
    rule_id: str
    rule_version: int = Field(ge=1)
    target_id: str
    source_revision_ids: list[RevisionId]
    status: Literal["pass", "fail", "error", "skipped"]
    severity: str
    affected_rows: int | None = Field(default=None, ge=0)
    observed: Any | None = None
    expected: Any | None = None
    sample_evidence: list[EvidenceReference]
    pipeline_run_id: PipelineRunId


# ---------------------------------------------------------------------------
# Asset assertion
# ---------------------------------------------------------------------------


class AssetAssertion(BaseModel):
    """A field-level assertion about a catalog asset."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    assertion_id: str
    asset_id: AssetId
    source_revision_id: RevisionId | None
    field_path: str
    value: Any
    assertion_type: Literal["SOURCE", "DERIVED", "PROPOSED", "REVIEWED"]
    confidence: float | None = Field(default=None, ge=0, le=1)
    status: Literal["active", "superseded", "rejected"]
    evidence: list[EvidenceReference]
    created_at: datetime


# ---------------------------------------------------------------------------
# Anomaly
# ---------------------------------------------------------------------------


class Anomaly(BaseModel):
    """A quality anomaly detected during evaluation.

    Corresponds to ``QualityAnomaly`` in the spec.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    anomaly_id: str
    target_type: str
    target_id: str
    anomaly_type: str
    severity: Literal["info", "low", "medium", "high", "critical"]
    status: Literal["open", "under_review", "accepted", "resolved", "rejected"]
    summary: str
    rule_id: str
    rule_version: int = Field(ge=1)
    evidence: list[EvidenceReference]
    first_seen_at: datetime
    last_seen_at: datetime


# ---------------------------------------------------------------------------
# Quarantine record
# ---------------------------------------------------------------------------


class QuarantineRecord(BaseModel):
    """A record of rows or objects quarantined during parsing or quality checks."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    quarantine_id: str
    source_revision_id: RevisionId
    table_contract_id: TableContractId
    reason_code: str
    severity: Literal["info", "low", "medium", "high", "critical"] = "medium"
    row_count: int = Field(default=0, ge=0)
    objects: list[Any] = Field(default_factory=list)
    sample_evidence: list[EvidenceReference] = Field(default_factory=list)
    created_at: datetime


# ---------------------------------------------------------------------------
# Review decision
# ---------------------------------------------------------------------------


class ReviewDecision(BaseModel):
    """A human review decision on an assertion, anomaly, or report."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    review_decision_id: str
    target_type: Literal["assertion", "anomaly", "policy_exception", "report"]
    target_id: str
    decision: Literal["approve", "reject", "supersede", "needs_more_evidence"]
    reason: str
    reviewer_id: str
    evidence: list[EvidenceReference]
    supersedes_decision_id: str | None = None
    created_at: datetime
