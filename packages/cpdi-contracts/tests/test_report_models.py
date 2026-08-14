"""Tests for report input, claim, artifact, and template models."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from cpdi_contracts import (
    Claim,
    EvidenceReference,
    HashRef,
    ObjectKey,
    ObjectRef,
    ReportArtifact,
    ReportInput,
    ReportRequest,
    ReportResult,
    ReportTemplate,
)
from cpdi_contracts.ids import QueryExecutionId, ReportId, RevisionId

SHA256_EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
NOW = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)


def _hash() -> HashRef:
    return HashRef(hex_digest=SHA256_EMPTY)


def _evidence_ref() -> EvidenceReference:
    return EvidenceReference(
        evidence_id="ev-1",
        evidence_type="report_artifact",
        object_id="obj-1",
        label="primary",
        access_class="public",
    )


def _object_ref() -> ObjectRef:
    return ObjectRef(
        bucket="reports",
        key=ObjectKey("report-1/input.json"),
        sha256=_hash(),
        size_bytes=2048,
    )


def _claim(**overrides: object) -> Claim:
    payload: dict[str, object] = {
        "claim_id": "cl-1",
        "claim_type": "metric",
        "text": "Population grew by 5%",
        "evidence": [_evidence_ref()],
        "query_execution_id": "qe-1",
        "verified": True,
        "verification_codes": [],
    }
    payload.update(overrides)
    return Claim.model_validate(payload)


def _report_input(**overrides: object) -> ReportInput:
    payload: dict[str, object] = {
        "contract_version": "1.0",
        "report_id": "rep-1",
        "template_code": "pop_summary",
        "template_version": 1,
        "template_hash": _hash(),
        "generated_for": {"geography_id": "05001"},
        "claims": [_claim()],
        "sections": [{"code": "summary", "body": "..."}],
        "caveats": ["Data as of 2024"],
        "source_revision_ids": ["rev-1"],
        "author": "user-1",
        "reviewer": None,
        "generated_at": NOW,
    }
    payload.update(overrides)
    return ReportInput.model_validate(payload)


def _report_artifact(**overrides: object) -> ReportArtifact:
    payload: dict[str, object] = {
        "kind": "html",
        "object": _object_ref(),
        "artifact_hash": _hash(),
    }
    payload.update(overrides)
    return ReportArtifact.model_validate(payload)


def _report_result(**overrides: object) -> ReportResult:
    payload: dict[str, object] = {
        "report_id": "rep-1",
        "status": "ready_for_review",
        "input_hash": _hash(),
        "artifacts": [_report_artifact()],
        "warnings": [],
        "completed_at": NOW,
    }
    payload.update(overrides)
    return ReportResult.model_validate(payload)


def _report_request(**overrides: object) -> ReportRequest:
    payload: dict[str, object] = {
        "report_id": "rep-1",
        "template_code": "pop_summary",
        "template_version": 1,
        "tenant_id": "tenant-1",
        "requested_by": "user-1",
        "locale": "es-CO",
        "parameters": {"geography_id": "05001"},
        "idempotency_key": "test-commit-1-v1",
    }
    payload.update(overrides)
    return ReportRequest.model_validate(payload)


def _report_template(**overrides: object) -> ReportTemplate:
    payload: dict[str, object] = {
        "template_code": "pop_summary",
        "version": 1,
        "display_name": "Population Summary",
        "description": "Summary of population metrics",
        "owner_package_id": "P18",
        "required_parameters": ["geography_id"],
        "section_codes": ["summary"],
        "jinja_template_hash": _hash(),
        "default_locale": "es-CO",
    }
    payload.update(overrides)
    return ReportTemplate.model_validate(payload)


FACTORIES = [
    _claim,
    _report_input,
    _report_artifact,
    _report_result,
    _report_request,
    _report_template,
]


@pytest.mark.parametrize("factory", FACTORIES)
def test_report_models_instantiate(factory: object) -> None:
    """Each report-domain model accepts valid data."""
    assert factory() is not None  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_report_models_reject_unknown_fields(factory: object) -> None:
    """Every report model forbids unknown fields."""
    with pytest.raises(ValidationError):
        factory(unknown_field="nope")  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_report_models_are_frozen(factory: object) -> None:
    """Every report model is immutable."""
    model = factory()  # type: ignore[operator]
    field_name = next(iter(model.model_fields))
    with pytest.raises((ValidationError, TypeError)):
        setattr(model, field_name, getattr(model, field_name))


@pytest.mark.parametrize("factory", FACTORIES)
def test_report_models_json_round_trip(factory: object) -> None:
    """Report models serialize and deserialize without loss."""
    model = factory()  # type: ignore[operator]
    restored = type(model).model_validate_json(model.model_dump_json())
    assert restored == model


def test_claim_typed_id() -> None:
    """Claim wraps a typed query execution ID."""
    claim = _claim()
    assert claim.query_execution_id == QueryExecutionId("qe-1")
    assert claim.claim_type == "metric"
    assert claim.verified is True


def test_report_input_typed_ids() -> None:
    """ReportInput wraps typed report and revision IDs."""
    report_input = _report_input()
    assert report_input.report_id == ReportId("rep-1")
    assert report_input.source_revision_ids == [RevisionId("rev-1")]
    assert report_input.contract_version == "1.0"


def test_report_artifact_object_ref() -> None:
    """ReportArtifact stores an ObjectRef."""
    artifact = _report_artifact()
    assert artifact.kind == "html"
    assert artifact.object.size_bytes == 2048
    assert artifact.artifact_hash.hex_digest == SHA256_EMPTY


def test_report_result_status() -> None:
    """ReportResult enforces status literal."""
    result = _report_result()
    assert result.status == "ready_for_review"
    with pytest.raises(ValidationError):
        _report_result(status="invalid")  # type: ignore[arg-type]


def test_report_template_fields() -> None:
    """ReportTemplate stores template metadata."""
    template = _report_template()
    assert template.template_code == "pop_summary"
    assert template.owner_package_id == "P18"
    assert template.required_parameters == ["geography_id"]
