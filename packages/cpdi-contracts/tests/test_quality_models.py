"""Tests for quality rule, assertion, anomaly, quarantine, and review models."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from cpdi_contracts import (
    Anomaly,
    AssetAssertion,
    EvidenceReference,
    QualityResult,
    QualityRule,
    QuarantineRecord,
    ReviewDecision,
)
from cpdi_contracts.ids import AssetId, PipelineRunId, QualityResultId, RevisionId, TableContractId

NOW = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)


def _evidence_ref() -> EvidenceReference:
    return EvidenceReference(
        evidence_id="ev-1",
        evidence_type="review_decision",
        object_id="obj-1",
        label="primary",
        access_class="public",
    )


def _quality_rule(**overrides: object) -> QualityRule:
    payload: dict[str, object] = {
        "rule_id": "qr-1",
        "version": 1,
        "owner_package_id": "P13",
        "target_contract_id": "tc-1",
        "mode": "block",
        "severity": "high",
        "description": "No null IDs",
        "parameters": {"column": "id"},
    }
    payload.update(overrides)
    return QualityRule.model_validate(payload)


def _quality_result(**overrides: object) -> QualityResult:
    payload: dict[str, object] = {
        "quality_result_id": "qres-1",
        "rule_id": "qr-1",
        "rule_version": 1,
        "target_id": "asset-1",
        "source_revision_ids": ["rev-1"],
        "status": "fail",
        "severity": "high",
        "affected_rows": 3,
        "observed": None,
        "expected": "non-null",
        "sample_evidence": [_evidence_ref()],
        "pipeline_run_id": "pipe-1",
    }
    payload.update(overrides)
    return QualityResult.model_validate(payload)


def _asset_assertion(**overrides: object) -> AssetAssertion:
    payload: dict[str, object] = {
        "assertion_id": "as-1",
        "asset_id": "asset-1",
        "source_revision_id": "rev-1",
        "field_path": "title",
        "value": "Population 2024",
        "assertion_type": "SOURCE",
        "confidence": 0.95,
        "status": "active",
        "evidence": [_evidence_ref()],
        "created_at": NOW,
    }
    payload.update(overrides)
    return AssetAssertion.model_validate(payload)


def _anomaly(**overrides: object) -> Anomaly:
    payload: dict[str, object] = {
        "anomaly_id": "an-1",
        "target_type": "materialization",
        "target_id": "mat-1",
        "anomaly_type": "row_count_drift",
        "severity": "high",
        "status": "open",
        "summary": "Row count dropped 20%",
        "rule_id": "qr-1",
        "rule_version": 1,
        "evidence": [_evidence_ref()],
        "first_seen_at": NOW,
        "last_seen_at": NOW,
    }
    payload.update(overrides)
    return Anomaly.model_validate(payload)


def _quarantine_record(**overrides: object) -> QuarantineRecord:
    payload: dict[str, object] = {
        "quarantine_id": "q-1",
        "source_revision_id": "rev-1",
        "table_contract_id": "tc-1",
        "reason_code": "schema_mismatch",
        "severity": "high",
        "row_count": 5,
        "objects": [],
        "sample_evidence": [],
        "created_at": NOW,
    }
    payload.update(overrides)
    return QuarantineRecord.model_validate(payload)


def _review_decision(**overrides: object) -> ReviewDecision:
    payload: dict[str, object] = {
        "review_decision_id": "rd-1",
        "target_type": "anomaly",
        "target_id": "an-1",
        "decision": "approve",
        "reason": "Verified against source",
        "reviewer_id": "user-1",
        "evidence": [_evidence_ref()],
        "supersedes_decision_id": None,
        "created_at": NOW,
    }
    payload.update(overrides)
    return ReviewDecision.model_validate(payload)


FACTORIES = [
    _quality_rule,
    _quality_result,
    _asset_assertion,
    _anomaly,
    _quarantine_record,
    _review_decision,
]


@pytest.mark.parametrize("factory", FACTORIES)
def test_quality_models_instantiate(factory: object) -> None:
    """Each quality-domain model accepts valid data."""
    assert factory() is not None  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_quality_models_reject_unknown_fields(factory: object) -> None:
    """Every quality model forbids unknown fields."""
    with pytest.raises(ValidationError):
        factory(unknown_field="nope")  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_quality_models_are_frozen(factory: object) -> None:
    """Every quality model is immutable."""
    model = factory()  # type: ignore[operator]
    field_name = next(iter(model.model_fields))
    with pytest.raises((ValidationError, TypeError)):
        setattr(model, field_name, getattr(model, field_name))


@pytest.mark.parametrize("factory", FACTORIES)
def test_quality_models_json_round_trip(factory: object) -> None:
    """Quality models serialize and deserialize without loss."""
    model = factory()  # type: ignore[operator]
    restored = type(model).model_validate_json(model.model_dump_json())
    assert restored == model


def test_quality_rule_typed_ids() -> None:
    """QualityRule stores a typed target contract ID."""
    rule = _quality_rule()
    assert rule.target_contract_id == TableContractId("tc-1")
    assert rule.mode == "block"


def test_asset_assertion_typed_ids() -> None:
    """AssetAssertion wraps typed asset and revision IDs."""
    assertion = _asset_assertion()
    assert assertion.asset_id == AssetId("asset-1")
    assert assertion.source_revision_id == RevisionId("rev-1")
    assert assertion.confidence == 0.95


def test_anomaly_severity_and_status() -> None:
    """Anomaly enforces severity and status literals."""
    anomaly = _anomaly()
    assert anomaly.severity == "high"
    assert anomaly.status == "open"
    with pytest.raises(ValidationError):
        _anomaly(severity="unknown")  # type: ignore[arg-type]


def test_quarantine_record_typed_ids() -> None:
    """QuarantineRecord wraps typed revision and contract IDs."""
    record = _quarantine_record()
    assert record.source_revision_id == RevisionId("rev-1")
    assert record.table_contract_id == TableContractId("tc-1")


def test_review_decision_literals() -> None:
    """ReviewDecision enforces target_type and decision literals."""
    decision = _review_decision()
    assert decision.target_type == "anomaly"
    assert decision.decision == "approve"
    with pytest.raises(ValidationError):
        _review_decision(decision="maybe")  # type: ignore[arg-type]


def test_quality_result_typed_ids() -> None:
    """QualityResult wraps typed result and pipeline IDs."""
    result = _quality_result()
    assert result.quality_result_id == QualityResultId("qres-1")
    assert result.pipeline_run_id == PipelineRunId("pipe-1")
