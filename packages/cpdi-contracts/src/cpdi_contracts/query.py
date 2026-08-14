"""Approved analytical query request and response models.

All models use Pydantic v2 with ``extra="forbid"`` and ``frozen=True``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from cpdi_contracts.evidence import EvidenceReference
from cpdi_contracts.ids import HashRef, QueryExecutionId

# ---------------------------------------------------------------------------
# Query limits
# ---------------------------------------------------------------------------


class QueryLimits(BaseModel):
    """Bounded execution limits for an analytical query."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_rows: int = Field(default=1000, ge=1, le=10000)
    max_result_bytes: int = Field(default=5_000_000, ge=1024)
    timeout_seconds: int = Field(default=15, ge=1, le=60)
    max_threads: int = Field(default=2, ge=1, le=4)
    memory_limit_mb: int = Field(default=1024, ge=128)


# ---------------------------------------------------------------------------
# Query column
# ---------------------------------------------------------------------------


class QueryColumn(BaseModel):
    """A result column with a logical type."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    logical_type: str


# ---------------------------------------------------------------------------
# Approved query parameter and definition
# ---------------------------------------------------------------------------


class ApprovedQueryParameter(BaseModel):
    """A typed parameter accepted by an approved query."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    logical_type: Literal[
        "string", "integer", "number", "boolean", "date", "datetime", "string_list"
    ]
    required: bool = True
    nullable: bool = False
    minimum: Decimal | None = None
    maximum: Decimal | None = None
    max_length: int | None = Field(default=None, ge=1)
    max_items: int | None = Field(default=None, ge=1)


class ApprovedQueryDefinition(BaseModel):
    """A frozen approved query definition registered in the query registry."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    approved_query_id: str
    version: str
    display_name: str
    description: str
    required_permission: str
    allowed_purposes: list[str]
    parameters: list[ApprovedQueryParameter]
    result_columns: list[QueryColumn]
    approved_views: list[str]
    approved_functions: list[str]
    default_limits: QueryLimits
    hard_limits: QueryLimits
    definition_hash: HashRef
    result_schema_hash: HashRef
    evidence_mapping_version: str


# ---------------------------------------------------------------------------
# Approved analytical query request
# ---------------------------------------------------------------------------


class ApprovedAnalyticalQueryRequest(BaseModel):
    """A request to execute an approved analytical query by ID and parameters.

    Contains no SQL text; only a registered query ID and typed parameters.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    approved_query_id: str = Field(min_length=1, max_length=200)
    parameters: dict[str, Any] = Field(default_factory=dict)
    limits: QueryLimits = Field(default_factory=QueryLimits)


# ---------------------------------------------------------------------------
# Analytical query response
# ---------------------------------------------------------------------------


class AnalyticalQueryResponse(BaseModel):
    """The result of executing an approved analytical query."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    query_execution_id: QueryExecutionId
    approved_query_id: str
    approved_query_version: str
    query_definition_hash: HashRef
    parameter_hash: HashRef
    result_schema_hash: HashRef
    columns: list[QueryColumn]
    rows: list[list[Any]]
    row_count: int = Field(ge=0)
    truncated: bool
    result_hash: HashRef
    evidence: list[EvidenceReference]
    duration_ms: int = Field(ge=0)
    warnings: list[str]
