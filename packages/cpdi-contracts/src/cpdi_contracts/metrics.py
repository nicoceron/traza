"""Metric definition, observation, and profile models.

All models use Pydantic v2 with ``extra="forbid"`` and ``frozen=True``.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from cpdi_contracts.evidence import EvidenceReference
from cpdi_contracts.ids import (
    HashRef,
    MetricVersionId,
    PipelineRunId,
    QueryExecutionId,
    RevisionId,
)
from cpdi_contracts.parser import ColumnContract

# ---------------------------------------------------------------------------
# Metric definition
# ---------------------------------------------------------------------------


class MetricDefinition(BaseModel):
    """A registered metric definition pointing to its current approved version."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    metric_code: str
    display_name: str
    description: str
    unit: str
    dimensions: list[str]
    current_version_id: MetricVersionId
    methodology_document_ids: list[str]


# ---------------------------------------------------------------------------
# Metric version
# ---------------------------------------------------------------------------


class MetricVersion(BaseModel):
    """A specific approved version of a metric definition."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    metric_version_id: MetricVersionId
    metric_code: str
    version: int = Field(ge=1)
    approved_query_id: str
    query_hash: HashRef
    parameter_schema: dict[str, Any]
    source_dependencies: list[str]
    geography_scheme: str | None
    valid_from: date
    valid_to: date | None


# ---------------------------------------------------------------------------
# Metric observation (result)
# ---------------------------------------------------------------------------


class MetricObservation(BaseModel):
    """The result of executing a metric version.

    Corresponds to ``MetricResult`` in the spec.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    metric_version_id: MetricVersionId
    query_execution_id: QueryExecutionId
    columns: list[ColumnContract]
    rows: list[dict[str, Any]]
    result_hash: HashRef
    evidence: list[EvidenceReference]
    warnings: list[str]


# ---------------------------------------------------------------------------
# Metric profile
# ---------------------------------------------------------------------------


class MetricProfile(BaseModel):
    """A profile of metric observations for a target (geography or entity)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    target_id: str
    target_type: str
    as_of: date | None
    observations: list[MetricObservation]
    source_revision_ids: list[RevisionId]
    pipeline_run_id: PipelineRunId | None
    caveats: list[str]
