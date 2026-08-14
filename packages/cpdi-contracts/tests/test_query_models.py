"""Tests for approved analytical query request and response models."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from cpdi_contracts import (
    AnalyticalQueryResponse,
    ApprovedAnalyticalQueryRequest,
    ApprovedQueryDefinition,
    ApprovedQueryParameter,
    EvidenceReference,
    HashRef,
    QueryColumn,
    QueryLimits,
)
from cpdi_contracts.ids import QueryExecutionId

SHA256_EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def _hash() -> HashRef:
    return HashRef(hex_digest=SHA256_EMPTY)


def _evidence_ref() -> EvidenceReference:
    return EvidenceReference(
        evidence_id="ev-1",
        evidence_type="query_execution",
        object_id="obj-1",
        label="primary",
        access_class="public",
    )


def _query_limits(**overrides: object) -> QueryLimits:
    payload: dict[str, object] = {
        "max_rows": 1000,
        "max_result_bytes": 5_000_000,
        "timeout_seconds": 15,
        "max_threads": 2,
        "memory_limit_mb": 1024,
    }
    payload.update(overrides)
    return QueryLimits.model_validate(payload)


def _query_column(**overrides: object) -> QueryColumn:
    payload: dict[str, object] = {"name": "geography_id", "logical_type": "string"}
    payload.update(overrides)
    return QueryColumn.model_validate(payload)


def _approved_query_parameter(**overrides: object) -> ApprovedQueryParameter:
    payload: dict[str, object] = {
        "name": "year",
        "logical_type": "integer",
        "required": True,
        "nullable": False,
        "minimum": Decimal(2000),
        "maximum": Decimal(2100),
        "max_length": None,
        "max_items": None,
    }
    payload.update(overrides)
    return ApprovedQueryParameter.model_validate(payload)


def _approved_query_definition(**overrides: object) -> ApprovedQueryDefinition:
    payload: dict[str, object] = {
        "approved_query_id": "aq-1",
        "version": "1.0",
        "display_name": "Population by Geography",
        "description": "Returns population by geography",
        "required_permission": "metric:read",
        "allowed_purposes": ["analysis"],
        "parameters": [_approved_query_parameter()],
        "result_columns": [_query_column()],
        "approved_views": ["silver.population"],
        "approved_functions": ["SUM", "COUNT"],
        "default_limits": _query_limits(),
        "hard_limits": _query_limits(max_rows=10000),
        "definition_hash": _hash(),
        "result_schema_hash": _hash(),
        "evidence_mapping_version": "1.0",
    }
    payload.update(overrides)
    return ApprovedQueryDefinition.model_validate(payload)


def _approved_analytical_query_request(**overrides: object) -> ApprovedAnalyticalQueryRequest:
    payload: dict[str, object] = {
        "approved_query_id": "aq-1",
        "parameters": {"year": 2024},
        "limits": _query_limits(),
    }
    payload.update(overrides)
    return ApprovedAnalyticalQueryRequest.model_validate(payload)


def _analytical_query_response(**overrides: object) -> AnalyticalQueryResponse:
    payload: dict[str, object] = {
        "query_execution_id": "qe-1",
        "approved_query_id": "aq-1",
        "approved_query_version": "1.0",
        "query_definition_hash": _hash(),
        "parameter_hash": _hash(),
        "result_schema_hash": _hash(),
        "columns": [_query_column()],
        "rows": [["05001"], ["05002"]],
        "row_count": 2,
        "truncated": False,
        "result_hash": _hash(),
        "evidence": [_evidence_ref()],
        "duration_ms": 120,
        "warnings": [],
    }
    payload.update(overrides)
    return AnalyticalQueryResponse.model_validate(payload)


FACTORIES = [
    _query_limits,
    _query_column,
    _approved_query_parameter,
    _approved_query_definition,
    _approved_analytical_query_request,
    _analytical_query_response,
]


@pytest.mark.parametrize("factory", FACTORIES)
def test_query_models_instantiate(factory: object) -> None:
    """Each query-domain model accepts valid data."""
    assert factory() is not None  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_query_models_reject_unknown_fields(factory: object) -> None:
    """Every query model forbids unknown fields."""
    with pytest.raises(ValidationError):
        factory(unknown_field="nope")  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_query_models_are_frozen(factory: object) -> None:
    """Every query model is immutable."""
    model = factory()  # type: ignore[operator]
    field_name = next(iter(model.model_fields))
    with pytest.raises((ValidationError, TypeError)):
        setattr(model, field_name, getattr(model, field_name))


@pytest.mark.parametrize("factory", FACTORIES)
def test_query_models_json_round_trip(factory: object) -> None:
    """Query models serialize and deserialize without loss."""
    model = factory()  # type: ignore[operator]
    restored = type(model).model_validate_json(model.model_dump_json())
    assert restored == model


def test_query_limits_defaults() -> None:
    """QueryLimits has sensible defaults."""
    limits = QueryLimits()
    assert limits.max_rows == 1000
    assert limits.timeout_seconds == 15


def test_approved_query_request_no_sql() -> None:
    """ApprovedAnalyticalQueryRequest has no SQL text field."""
    request = _approved_analytical_query_request()
    assert request.approved_query_id == "aq-1"
    assert "sql" not in request.model_fields
    assert request.parameters == {"year": 2024}


def test_approved_query_request_rejects_empty_id() -> None:
    """ApprovedAnalyticalQueryRequest rejects empty query IDs."""
    with pytest.raises(ValidationError):
        _approved_analytical_query_request(approved_query_id="")


def test_analytical_query_response_typed_id() -> None:
    """AnalyticalQueryResponse wraps a typed execution ID."""
    response = _analytical_query_response()
    assert response.query_execution_id == QueryExecutionId("qe-1")
    assert response.row_count == 2
    assert response.truncated is False
