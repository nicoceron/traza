"""Tests for the contract compatibility checker."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cpdi_contracts.compatibility import (
    SchemaChange,
    check_compatibility,
    compare_schemas,
    has_breaking_changes,
)


def _schema(properties: dict, required: list[str] | None = None) -> dict:
    """Build a minimal JSON schema dict for testing."""
    out: dict = {"type": "object", "properties": properties}
    if required is not None:
        out["required"] = required
    return out


# ---------------------------------------------------------------------------
# compare_schemas classification
# ---------------------------------------------------------------------------


def test_field_removal_is_breaking() -> None:
    """Removing a field is a breaking change."""
    baseline = _schema({"id": {"type": "string"}, "name": {"type": "string"}}, ["id"])
    current = _schema({"id": {"type": "string"}}, ["id"])
    changes = compare_schemas(baseline, current, model_name="M")
    breaking = [c for c in changes if c.kind == "breaking"]
    assert any("removed" in c.description for c in breaking)
    assert has_breaking_changes(changes)


def test_type_change_is_breaking() -> None:
    """Changing a field's type is a breaking change."""
    baseline = _schema({"id": {"type": "string"}}, ["id"])
    current = _schema({"id": {"type": "integer"}}, ["id"])
    changes = compare_schemas(baseline, current, model_name="M")
    breaking = [c for c in changes if c.kind == "breaking"]
    assert any("type changed" in c.description for c in breaking)
    assert has_breaking_changes(changes)


def test_new_optional_field_is_additive() -> None:
    """Adding an optional field is additive (non-breaking)."""
    baseline = _schema({"id": {"type": "string"}}, ["id"])
    current = _schema({"id": {"type": "string"}, "label": {"type": "string"}}, ["id"])
    changes = compare_schemas(baseline, current, model_name="M")
    additive = [c for c in changes if c.kind == "additive"]
    assert any("label" in c.description for c in additive)
    assert not has_breaking_changes(changes)


def test_new_required_field_is_breaking() -> None:
    """Adding a new required field is a breaking change."""
    baseline = _schema({"id": {"type": "string"}}, ["id"])
    current = _schema({"id": {"type": "string"}, "owner": {"type": "string"}}, ["id", "owner"])
    changes = compare_schemas(baseline, current, model_name="M")
    breaking = [c for c in changes if c.kind == "breaking"]
    assert any("owner" in c.description for c in breaking)
    assert has_breaking_changes(changes)


def test_optional_becomes_required_is_breaking() -> None:
    """An existing optional field becoming required is breaking."""
    baseline = _schema({"id": {"type": "string"}, "label": {"type": "string"}}, ["id"])
    current = _schema({"id": {"type": "string"}, "label": {"type": "string"}}, ["id", "label"])
    changes = compare_schemas(baseline, current, model_name="M")
    breaking = [c for c in changes if c.kind == "breaking"]
    assert any("became required" in c.description for c in breaking)
    assert has_breaking_changes(changes)


def test_no_changes_returns_empty() -> None:
    """Identical schemas produce no changes."""
    schema = _schema({"id": {"type": "string"}}, ["id"])
    assert compare_schemas(schema, schema, model_name="M") == []


# ---------------------------------------------------------------------------
# check_compatibility directory-level
# ---------------------------------------------------------------------------


def test_check_compatibility_detects_breaking(tmp_path: Path) -> None:
    """check_compatibility flags a removed model as breaking."""
    baseline = tmp_path / "baseline"
    current = tmp_path / "current"
    baseline.mkdir()
    current.mkdir()
    (baseline / "Model.json").write_text(
        json.dumps(_schema({"id": {"type": "string"}}, ["id"])), encoding="utf-8"
    )
    # current has no Model.json -> removed
    changes = check_compatibility(baseline, current)
    assert has_breaking_changes(changes)
    assert any(c.description == "model schema removed" for c in changes)


def test_check_compatibility_additive_only(tmp_path: Path) -> None:
    """check_compatibility reports additive changes without breaking."""
    baseline = tmp_path / "baseline"
    current = tmp_path / "current"
    baseline.mkdir()
    current.mkdir()
    (baseline / "M.json").write_text(
        json.dumps(_schema({"id": {"type": "string"}}, ["id"])), encoding="utf-8"
    )
    (current / "M.json").write_text(
        json.dumps(_schema({"id": {"type": "string"}, "note": {"type": "string"}}, ["id"])),
        encoding="utf-8",
    )
    changes = check_compatibility(baseline, current)
    assert not has_breaking_changes(changes)
    assert any(c.kind == "additive" for c in changes)


def test_check_compatibility_self_baseline_no_changes(tmp_path: Path) -> None:
    """Comparing a directory against itself yields no breaking changes."""
    d = tmp_path / "schemas"
    d.mkdir()
    (d / "M.json").write_text(
        json.dumps(_schema({"id": {"type": "string"}}, ["id"])), encoding="utf-8"
    )
    changes = check_compatibility(d, d)
    assert changes == []
    assert not has_breaking_changes(changes)


def test_schema_change_is_frozen() -> None:
    """SchemaChange is a frozen dataclass."""
    change = SchemaChange("M", "breaking", "field removed: id")
    with pytest.raises((AttributeError, TypeError)):
        change.kind = "additive"  # type: ignore[misc]
