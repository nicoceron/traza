"""Parser, table-contract, Arrow-schema, parse-summary, and lake-commit models.

All models use Pydantic v2 with ``extra="forbid"`` and ``frozen=True``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from cpdi_contracts.ids import (
    AssetId,
    HashRef,
    ObjectRef,
    PipelineRunId,
    RevisionId,
    TableContractId,
)

# ---------------------------------------------------------------------------
# Column contract
# ---------------------------------------------------------------------------


class ColumnContract(BaseModel):
    """A single column definition within a table contract."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    logical_type: str
    nullable: bool
    description: str
    source_field: str | None = None
    privacy_class: str = "PUBLIC"
    accepted_values: list[Any] | None = None


# ---------------------------------------------------------------------------
# Table contract
# ---------------------------------------------------------------------------


class TableContract(BaseModel):
    """A frozen contract describing a lakehouse table's shape and ownership."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_id: TableContractId
    contract_version: str
    zone: Literal["bronze", "silver", "quality", "gold", "report"]
    table_name: str
    owner_package_id: str
    columns: list[ColumnContract]
    key_columns: list[str]
    partition_columns: list[str]
    write_mode: Literal["append", "replace_snapshot", "replace_partition", "merge"]
    source_dependencies: list[str]
    quality_rule_ids: list[str]


# ---------------------------------------------------------------------------
# Arrow schema declaration
# ---------------------------------------------------------------------------


class ArrowSchemaDeclaration(BaseModel):
    """A deterministic Arrow schema declaration for a table contract.

    The schema hash must match the ``schema_hash`` recorded in the table
    contract fixture and is used for change detection.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    table_contract_id: TableContractId
    table_contract_version: str
    fields: list[ColumnContract]
    schema_hash: HashRef
    arrow_type_overrides: dict[str, str] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Parse summary
# ---------------------------------------------------------------------------


class ParseSummary(BaseModel):
    """A summary of a single parse execution against a source revision."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    parser_id: str
    parser_version: str
    source_revision_id: RevisionId
    input_hash: HashRef
    table_contract_id: TableContractId
    table_contract_version: str
    rows_seen: int = Field(ge=0)
    rows_emitted: int = Field(ge=0)
    rows_quarantined: int = Field(ge=0)
    schema_hash: HashRef
    warning_codes: list[str]
    quarantine_objects: list[ObjectRef]


# ---------------------------------------------------------------------------
# Lake commit
# ---------------------------------------------------------------------------


class LakeCommitRequest(BaseModel):
    """A request to commit a parsed batch to the lakehouse."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    idempotency_key: str
    table_contract_id: TableContractId
    table_contract_version: str
    target_table: str
    write_mode: Literal["append", "replace_snapshot", "replace_partition", "merge"]
    source_revision_ids: list[RevisionId]
    partition_values: dict[str, Any]
    expected_schema_hash: HashRef
    pipeline_run_id: PipelineRunId


class LakeCommitResult(BaseModel):
    """The result of a successful lakehouse commit."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    commit_id: str
    target_table: str
    snapshot_id: str | None
    rows_written: int = Field(ge=0)
    files_written: int = Field(ge=0)
    schema_hash: HashRef
    source_revision_ids: list[RevisionId]
    committed_at: datetime


# ---------------------------------------------------------------------------
# Batch lineage (referenced by parser runtime)
# ---------------------------------------------------------------------------


class BatchLineage(BaseModel):
    """Lineage metadata for a parsed batch."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_asset_id: AssetId
    source_revision_id: RevisionId
    source_file_key: str
    source_row_start: int | None = None
    source_row_end: int | None = None
    parser_id: str
    parser_version: str
    pipeline_run_id: PipelineRunId
