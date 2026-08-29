from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import polars as pl
import pytest

from cpdi_contracts import ContractViolation, CuratedBuildContext, HashRef, LakeSnapshotRef
from cpdi_metrics import (
    OFAC_GOLD_TABLE,
    OFAC_SANCTIONS_MATCH_CANDIDATE_MODEL_ID,
    OFAC_SANCTIONS_MATCH_CANDIDATE_MODEL_VERSION,
    OFAC_SANCTIONS_MATCH_CANDIDATE_TABLE_CONTRACT,
    OFAC_SOURCE_SYSTEM_ID,
    OFAC_SOURCE_TABLE,
    project_ofac_normalized_row,
    sanctions_match_candidate_model,
)

ROOT = Path(__file__).resolve().parents[3]


def normalized_row(**updates: object) -> dict[str, object]:
    row: dict[str, object] = {
        "source_system_id": OFAC_SOURCE_SYSTEM_ID,
        "candidate_id": "synthetic-source-entry-36",
        "candidate_name": "Synthetic public source entry",
        "candidate_type": "Entity",
        "programs": ["PROGRAM_LITERAL"],
        "match_status": "candidate_only",
        "quality_status": "pass",
        "record_status": "match_candidate",
        "source_asset_id": "asset-ofac-fixture",
        "source_revision_id": "revision-ofac-fixture",
        "evidence_id": "evidence-ofac-fixture",
        "evidence_type": "source_revision",
        "entity_resolution_status": "unresolved",
        "entity_resolution_method": "candidate_only_no_merge",
        "source_row_number": 1,
        "normalization_version": "p12.silver.v1",
    }
    row.update(updates)
    return row


def build_context() -> CuratedBuildContext:
    return CuratedBuildContext(
        model_id=OFAC_SANCTIONS_MATCH_CANDIDATE_MODEL_ID,
        model_version=OFAC_SANCTIONS_MATCH_CANDIDATE_MODEL_VERSION,
        source_snapshots=[
            LakeSnapshotRef(
                table_name=OFAC_SOURCE_TABLE,
                snapshot_id="snapshot-ofac-fixture",
                schema_hash=HashRef(hex_digest="a" * 64),
                row_count=1,
                committed_at=datetime(2026, 8, 27, tzinfo=UTC),
            )
        ],
        source_revision_ids=["revision-ofac-fixture"],
        target_contract=OFAC_SANCTIONS_MATCH_CANDIDATE_TABLE_CONTRACT,
        pipeline_run_id="pipeline-ofac-fixture",
    )


def test_projection_is_opaque_and_always_review_only() -> None:
    candidate = project_ofac_normalized_row(normalized_row())
    output = candidate.to_row()

    assert candidate.candidate_ref.startswith("ofac_candidate_")
    assert "synthetic-source-entry-36" not in candidate.candidate_ref
    assert "Synthetic public source entry" not in candidate.candidate_ref
    assert set(output) == {
        "candidate_ref",
        "candidate_type",
        "programs",
        "match_status",
        "match_reason_codes",
        "review_status",
        "promotion_status",
        "quality_status",
        "entity_resolution_status",
        "entity_resolution_method",
        "source_system_id",
        "source_asset_id",
        "source_revision_id",
        "evidence_id",
        "evidence_type",
        "source_row_number",
        "normalization_version",
    }
    assert output["match_status"] == "candidate_only"
    assert output["review_status"] == "review_required"
    assert output["promotion_status"] == "source_pending"
    assert output["entity_resolution_status"] == "unresolved"
    assert output["entity_resolution_method"] == "candidate_only_no_merge"
    assert output["match_reason_codes"] == [
        "source_list_entry_only",
        "no_subject_match_performed",
    ]
    assert "candidate_id" not in output
    assert "candidate_name" not in output


def test_safe_gold_fixture_declares_pending_non_pii_surface() -> None:
    fixture = json.loads(
        (ROOT / "fixtures" / "metrics" / "ofac_sanctions_candidate.json").read_text()
    )
    contract_columns = [
        column.name for column in OFAC_SANCTIONS_MATCH_CANDIDATE_TABLE_CONTRACT.columns
    ]
    assert fixture["contract_id"] == OFAC_SANCTIONS_MATCH_CANDIDATE_TABLE_CONTRACT.contract_id
    assert fixture["gold_table"] == OFAC_GOLD_TABLE
    assert fixture["status"] == "source_pending"
    assert fixture["promoted"] is False
    assert fixture["raw_identifiers_exposed"] is False
    assert fixture["required_columns"] == contract_columns
    assert set(fixture["forbidden_output_columns"]).isdisjoint(contract_columns)


@pytest.mark.parametrize(
    ("field", "value", "error_code"),
    [
        ("match_status", "matched", "OFAC_CANDIDATE_MATCH_STATUS_INVALID"),
        ("entity_resolution_status", "resolved", "OFAC_CANDIDATE_ENTITY_RESOLUTION_INVALID"),
    ],
)
def test_projection_rejects_adverse_or_unpinned_states(
    field: str, value: object, error_code: str
) -> None:
    row = normalized_row(**{field: value})
    with pytest.raises(ContractViolation) as raised:
        project_ofac_normalized_row(row)
    assert raised.value.to_error_detail().code == error_code


def test_model_consumes_p12_normalized_output_and_emits_safe_gold_rows() -> None:
    model = sanctions_match_candidate_model(
        lambda _context: {OFAC_SOURCE_TABLE: pl.DataFrame([normalized_row()]).lazy()}
    )
    batches = list(model.build(build_context()))
    assert len(batches) == 1
    assert batches[0].contract == OFAC_SANCTIONS_MATCH_CANDIDATE_TABLE_CONTRACT
    row = batches[0].batch.to_pylist()[0]
    assert row["promotion_status"] == "source_pending"
    assert row["review_status"] == "review_required"
    assert "candidate_id" not in row
    assert "candidate_name" not in row
    assert OFAC_GOLD_TABLE == OFAC_SANCTIONS_MATCH_CANDIDATE_TABLE_CONTRACT.table_name


def test_model_rejects_source_revision_drift() -> None:
    model = sanctions_match_candidate_model(
        lambda _context: {
            OFAC_SOURCE_TABLE: pl.DataFrame(
                [normalized_row(source_revision_id="revision-other")]
            ).lazy()
        }
    )
    with pytest.raises(ContractViolation) as raised:
        list(model.build(build_context()))
    assert raised.value.to_error_detail().code == "OFAC_CANDIDATE_SOURCE_REVISION_MISMATCH"


def test_model_rejects_source_columns_that_carry_personal_identifiers() -> None:
    source = normalized_row(phone="synthetic-phone")
    model = sanctions_match_candidate_model(
        lambda _context: {OFAC_SOURCE_TABLE: pl.DataFrame([source]).lazy()}
    )
    with pytest.raises(ContractViolation) as raised:
        list(model.build(build_context()))
    assert raised.value.to_error_detail().code == "OFAC_CANDIDATE_PII_SOURCE_COLUMN_REJECTED"
