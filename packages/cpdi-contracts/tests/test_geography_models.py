"""Tests for geography unit, version, crosswalk, and boundary models."""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from cpdi_contracts import (
    BoundaryReference,
    CrosswalkCandidate,
    EvidenceReference,
    GeographyCrosswalk,
    GeographyUnit,
    GeographyVersion,
)
from cpdi_contracts.ids import HashRef, ObjectKey, ObjectRef, RevisionId

DATE_FROM = date(2024, 1, 1)
DATE_TO = date(2024, 12, 31)


def _evidence_ref() -> EvidenceReference:
    return EvidenceReference(
        evidence_id="ev-1",
        evidence_type="review_decision",
        object_id="obj-1",
        label="primary",
        access_class="public",
    )


def _object_ref() -> ObjectRef:
    return ObjectRef(
        bucket="geographies",
        key=ObjectKey("divipola/boundary.parquet"),
        sha256=HashRef(
            hex_digest="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        ),
        size_bytes=1024,
    )


def _geography_unit(**overrides: object) -> GeographyUnit:
    payload: dict[str, object] = {
        "geography_id": "gu-1",
        "scheme": "DIVIPOLA",
        "code": "05001",
        "name": "Medellín",
        "level": "municipio",
        "parent_geography_id": "gu-dept-05",
        "valid_from": DATE_FROM,
        "valid_to": None,
        "geography_version_id": "gv-2024",
    }
    payload.update(overrides)
    return GeographyUnit.model_validate(payload)


def _geography_version(**overrides: object) -> GeographyVersion:
    payload: dict[str, object] = {
        "geography_version_id": "gv-2024",
        "scheme": "DIVIPOLA",
        "label": "DIVIPOLA 2024",
        "valid_from": DATE_FROM,
        "valid_to": DATE_TO,
        "source_revision_id": "rev-1",
        "boundary_object": _object_ref(),
        "status": "current",
    }
    payload.update(overrides)
    return GeographyVersion.model_validate(payload)


def _crosswalk_candidate(**overrides: object) -> CrosswalkCandidate:
    payload: dict[str, object] = {
        "target_geography_id": "gu-2",
        "weight": 1.0,
        "relation": "same",
        "evidence": [_evidence_ref()],
    }
    payload.update(overrides)
    return CrosswalkCandidate.model_validate(payload)


def _geography_crosswalk(**overrides: object) -> GeographyCrosswalk:
    payload: dict[str, object] = {
        "source_geography_id": "gu-1",
        "target_version_id": "gv-2024",
        "status": "resolved",
        "candidates": [_crosswalk_candidate()],
    }
    payload.update(overrides)
    return GeographyCrosswalk.model_validate(payload)


def _boundary_reference(**overrides: object) -> BoundaryReference:
    payload: dict[str, object] = {
        "boundary_id": "bnd-1",
        "geography_version_id": "gv-2024",
        "geography_id": "gu-1",
        "object_ref": _object_ref(),
        "source_revision_id": "rev-1",
        "crs": "EPSG:4326",
        "geometry_type": "Polygon",
        "bounds": (-77.0, 5.0, -72.0, 12.0),
        "schema_hash": None,
    }
    payload.update(overrides)
    return BoundaryReference.model_validate(payload)


FACTORIES = [
    _geography_unit,
    _geography_version,
    _crosswalk_candidate,
    _geography_crosswalk,
    _boundary_reference,
]


@pytest.mark.parametrize("factory", FACTORIES)
def test_geography_models_instantiate(factory: object) -> None:
    """Each geography-domain model accepts valid data."""
    assert factory() is not None  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_geography_models_reject_unknown_fields(factory: object) -> None:
    """Every geography model forbids unknown fields."""
    with pytest.raises(ValidationError):
        factory(unknown_field="nope")  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_geography_models_are_frozen(factory: object) -> None:
    """Every geography model is immutable."""
    model = factory()  # type: ignore[operator]
    field_name = next(iter(model.model_fields))
    with pytest.raises((ValidationError, TypeError)):
        setattr(model, field_name, getattr(model, field_name))


@pytest.mark.parametrize("factory", FACTORIES)
def test_geography_models_json_round_trip(factory: object) -> None:
    """Geography models serialize and deserialize without loss."""
    model = factory()  # type: ignore[operator]
    restored = type(model).model_validate_json(model.model_dump_json())
    assert restored == model


def test_geography_unit_fields() -> None:
    """GeographyUnit stores scheme, code, and level."""
    unit = _geography_unit()
    assert unit.scheme == "DIVIPOLA"
    assert unit.code == "05001"
    assert unit.level == "municipio"
    assert unit.parent_geography_id == "gu-dept-05"


def test_geography_version_status() -> None:
    """GeographyVersion enforces status literal."""
    version = _geography_version()
    assert version.status == "current"
    assert version.source_revision_id == RevisionId("rev-1")
    with pytest.raises(ValidationError):
        _geography_version(status="invalid")  # type: ignore[arg-type]


def test_geography_crosswalk_status() -> None:
    """GeographyCrosswalk enforces status literal."""
    crosswalk = _geography_crosswalk()
    assert crosswalk.status == "resolved"
    assert crosswalk.candidates[0].relation == "same"


def test_boundary_reference_crs() -> None:
    """BoundaryReference stores CRS and bounds."""
    boundary = _boundary_reference()
    assert boundary.crs == "EPSG:4326"
    assert boundary.bounds == (-77.0, 5.0, -72.0, 12.0)
    assert boundary.object_ref.size_bytes == 1024
