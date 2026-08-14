"""Tests for metric definition, observation, and profile models."""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from cpdi_contracts import (
    ColumnContract,
    EvidenceReference,
    HashRef,
    MetricDefinition,
    MetricObservation,
    MetricProfile,
    MetricVersion,
)
from cpdi_contracts.ids import MetricVersionId, PipelineRunId, QueryExecutionId, RevisionId

SHA256_EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
DATE_FROM = date(2024, 1, 1)


def _hash() -> HashRef:
    return HashRef(hex_digest=SHA256_EMPTY)


def _evidence_ref() -> EvidenceReference:
    return EvidenceReference(
        evidence_id="ev-1",
        evidence_type="metric_observation",
        object_id="obj-1",
        label="primary",
        access_class="public",
    )


def _column() -> ColumnContract:
    return ColumnContract(
        name="value",
        logical_type="number",
        nullable=False,
        description="Metric value",
    )


def _metric_definition(**overrides: object) -> MetricDefinition:
    payload: dict[str, object] = {
        "metric_code": "pop_total",
        "display_name": "Total Population",
        "description": "Total population count",
        "unit": "persons",
        "dimensions": ["geography_id", "year"],
        "current_version_id": "mv-1",
        "methodology_document_ids": ["doc-1"],
    }
    payload.update(overrides)
    return MetricDefinition.model_validate(payload)


def _metric_version(**overrides: object) -> MetricVersion:
    payload: dict[str, object] = {
        "metric_version_id": "mv-1",
        "metric_code": "pop_total",
        "version": 1,
        "approved_query_id": "aq-1",
        "query_hash": _hash(),
        "parameter_schema": {"year": "integer"},
        "source_dependencies": ["silver.population"],
        "geography_scheme": "DIVIPOLA",
        "valid_from": DATE_FROM,
        "valid_to": None,
    }
    payload.update(overrides)
    return MetricVersion.model_validate(payload)


def _metric_observation(**overrides: object) -> MetricObservation:
    payload: dict[str, object] = {
        "metric_version_id": "mv-1",
        "query_execution_id": "qe-1",
        "columns": [_column()],
        "rows": [{"value": 1000}],
        "result_hash": _hash(),
        "evidence": [_evidence_ref()],
        "warnings": [],
    }
    payload.update(overrides)
    return MetricObservation.model_validate(payload)


def _metric_profile(**overrides: object) -> MetricProfile:
    payload: dict[str, object] = {
        "target_id": "gu-1",
        "target_type": "geography",
        "as_of": DATE_FROM,
        "observations": [_metric_observation()],
        "source_revision_ids": ["rev-1"],
        "pipeline_run_id": "pipe-1",
        "caveats": [],
    }
    payload.update(overrides)
    return MetricProfile.model_validate(payload)


FACTORIES = [
    _metric_definition,
    _metric_version,
    _metric_observation,
    _metric_profile,
]


@pytest.mark.parametrize("factory", FACTORIES)
def test_metrics_models_instantiate(factory: object) -> None:
    """Each metrics-domain model accepts valid data."""
    assert factory() is not None  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_metrics_models_reject_unknown_fields(factory: object) -> None:
    """Every metrics model forbids unknown fields."""
    with pytest.raises(ValidationError):
        factory(unknown_field="nope")  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_metrics_models_are_frozen(factory: object) -> None:
    """Every metrics model is immutable."""
    model = factory()  # type: ignore[operator]
    field_name = next(iter(model.model_fields))
    with pytest.raises((ValidationError, TypeError)):
        setattr(model, field_name, getattr(model, field_name))


@pytest.mark.parametrize("factory", FACTORIES)
def test_metrics_models_json_round_trip(factory: object) -> None:
    """Metrics models serialize and deserialize without loss."""
    model = factory()  # type: ignore[operator]
    restored = type(model).model_validate_json(model.model_dump_json())
    assert restored == model


def test_metric_definition_typed_id() -> None:
    """MetricDefinition stores a typed current version ID."""
    definition = _metric_definition()
    assert definition.current_version_id == MetricVersionId("mv-1")
    assert definition.unit == "persons"


def test_metric_version_typed_id() -> None:
    """MetricVersion stores a typed version ID."""
    version = _metric_version()
    assert version.metric_version_id == MetricVersionId("mv-1")
    assert version.version == 1
    assert version.valid_from == DATE_FROM


def test_metric_observation_typed_ids() -> None:
    """MetricObservation wraps typed version and execution IDs."""
    obs = _metric_observation()
    assert obs.metric_version_id == MetricVersionId("mv-1")
    assert obs.query_execution_id == QueryExecutionId("qe-1")
    assert obs.rows[0]["value"] == 1000


def test_metric_profile_typed_ids() -> None:
    """MetricProfile wraps typed revision and pipeline IDs."""
    profile = _metric_profile()
    assert profile.source_revision_ids == [RevisionId("rev-1")]
    assert profile.pipeline_run_id == PipelineRunId("pipe-1")
    assert len(profile.observations) == 1
