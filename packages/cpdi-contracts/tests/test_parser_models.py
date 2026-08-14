"""Tests for parser, table-contract, Arrow-schema, and lake-commit models."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from cpdi_contracts import (
    ArrowSchemaDeclaration,
    BatchLineage,
    ColumnContract,
    LakeCommitRequest,
    LakeCommitResult,
    ObjectRef,
    ParseSummary,
    TableContract,
)
from cpdi_contracts.ids import HashRef, ObjectKey, PipelineRunId, RevisionId, TableContractId

SHA256_EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
NOW = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)


def _hash() -> HashRef:
    return HashRef(hex_digest=SHA256_EMPTY)


def _object_ref() -> ObjectRef:
    return ObjectRef(
        bucket="raw",
        key=ObjectKey("socrata/abc/body.bin"),
        sha256=_hash(),
        size_bytes=12,
    )


def _column(**overrides: object) -> ColumnContract:
    payload: dict[str, object] = {
        "name": "id",
        "logical_type": "string",
        "nullable": False,
        "description": "Identifier column",
    }
    payload.update(overrides)
    return ColumnContract.model_validate(payload)


def _table_contract(**overrides: object) -> TableContract:
    payload: dict[str, object] = {
        "contract_id": "tc-1",
        "contract_version": "1.0",
        "zone": "bronze",
        "table_name": "bronze.socrata_assets",
        "owner_package_id": "P09",
        "columns": [_column()],
        "key_columns": ["id"],
        "partition_columns": [],
        "write_mode": "append",
        "source_dependencies": ["socrata-datos-gov-co"],
        "quality_rule_ids": [],
    }
    payload.update(overrides)
    return TableContract.model_validate(payload)


def _arrow_declaration(**overrides: object) -> ArrowSchemaDeclaration:
    payload: dict[str, object] = {
        "table_contract_id": "tc-1",
        "table_contract_version": "1.0",
        "fields": [_column()],
        "schema_hash": _hash(),
    }
    payload.update(overrides)
    return ArrowSchemaDeclaration.model_validate(payload)


def _parse_summary(**overrides: object) -> ParseSummary:
    payload: dict[str, object] = {
        "parser_id": "csv-parser",
        "parser_version": "1.0.0",
        "source_revision_id": "rev-1",
        "input_hash": _hash(),
        "table_contract_id": "tc-1",
        "table_contract_version": "1.0",
        "rows_seen": 100,
        "rows_emitted": 95,
        "rows_quarantined": 5,
        "schema_hash": _hash(),
        "warning_codes": ["trailing_whitespace"],
        "quarantine_objects": [_object_ref()],
    }
    payload.update(overrides)
    return ParseSummary.model_validate(payload)


def _lake_commit_result(**overrides: object) -> LakeCommitResult:
    payload: dict[str, object] = {
        "commit_id": "commit-1",
        "target_table": "bronze.socrata_assets",
        "snapshot_id": "snap-1",
        "rows_written": 95,
        "files_written": 1,
        "schema_hash": _hash(),
        "source_revision_ids": ["rev-1"],
        "committed_at": NOW,
    }
    payload.update(overrides)
    return LakeCommitResult.model_validate(payload)


def _lake_commit_request(**overrides: object) -> LakeCommitRequest:
    payload: dict[str, object] = {
        "idempotency_key": "test-commit-1-v1",
        "table_contract_id": "tc-1",
        "table_contract_version": "1.0",
        "target_table": "bronze.socrata_assets",
        "write_mode": "append",
        "source_revision_ids": ["rev-1"],
        "partition_values": {},
        "expected_schema_hash": _hash(),
        "pipeline_run_id": "pipe-1",
    }
    payload.update(overrides)
    return LakeCommitRequest.model_validate(payload)


def _batch_lineage(**overrides: object) -> BatchLineage:
    payload: dict[str, object] = {
        "source_asset_id": "asset-1",
        "source_revision_id": "rev-1",
        "source_file_key": "socrata/abc/body.bin",
        "source_row_start": 0,
        "source_row_end": 99,
        "parser_id": "csv-parser",
        "parser_version": "1.0.0",
        "pipeline_run_id": "pipe-1",
    }
    payload.update(overrides)
    return BatchLineage.model_validate(payload)


FACTORIES = [
    _column,
    _table_contract,
    _arrow_declaration,
    _parse_summary,
    _lake_commit_result,
    _lake_commit_request,
    _batch_lineage,
]


@pytest.mark.parametrize("factory", FACTORIES)
def test_parser_models_instantiate(factory: object) -> None:
    """Each parser-domain model accepts valid data."""
    assert factory() is not None  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_parser_models_reject_unknown_fields(factory: object) -> None:
    """Every parser model forbids unknown fields."""
    with pytest.raises(ValidationError):
        factory(unknown_field="nope")  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_parser_models_are_frozen(factory: object) -> None:
    """Every parser model is immutable."""
    model = factory()  # type: ignore[operator]
    field_name = next(iter(model.model_fields))
    with pytest.raises((ValidationError, TypeError)):
        setattr(model, field_name, getattr(model, field_name))


@pytest.mark.parametrize("factory", FACTORIES)
def test_parser_models_json_round_trip(factory: object) -> None:
    """Parser models serialize and deserialize without loss."""
    model = factory()  # type: ignore[operator]
    restored = type(model).model_validate_json(model.model_dump_json())
    assert restored == model


def test_table_contract_typed_ids() -> None:
    """TableContract stores typed contract ID."""
    tc = _table_contract()
    assert tc.contract_id == TableContractId("tc-1")
    assert tc.zone == "bronze"
    assert tc.columns[0].name == "id"


def test_parse_summary_links_ids() -> None:
    """ParseSummary wraps typed revision and contract IDs."""
    ps = _parse_summary()
    assert ps.source_revision_id == RevisionId("rev-1")
    assert ps.table_contract_id == TableContractId("tc-1")
    assert ps.rows_seen == 100


def test_lake_commit_result_typed_ids() -> None:
    """LakeCommitResult wraps typed revision IDs."""
    result = _lake_commit_result()
    assert result.source_revision_ids == [RevisionId("rev-1")]
    assert result.committed_at == NOW


def test_lake_commit_request_typed_ids() -> None:
    """LakeCommitRequest wraps typed contract and pipeline IDs."""
    req = _lake_commit_request()
    assert req.table_contract_id == TableContractId("tc-1")
    assert req.pipeline_run_id == PipelineRunId("pipe-1")


def test_arrow_schema_declaration_hash() -> None:
    """ArrowSchemaDeclaration stores a schema hash."""
    decl = _arrow_declaration()
    assert decl.schema_hash.hex_digest == SHA256_EMPTY
    assert decl.fields[0].name == "id"


def test_column_contract_defaults() -> None:
    """ColumnContract defaults privacy_class to PUBLIC."""
    col = _column()
    assert col.privacy_class == "PUBLIC"
    assert col.source_field is None
