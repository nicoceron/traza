"""Tests for golden fixture generation and validation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from cpdi_contracts.fixtures import (
    INVALID_FIXTURES,
    VALID_FIXTURES,
    generate_fixtures,
    iter_invalid_fixtures,
    iter_valid_fixtures,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
VALID_DIR = REPO_ROOT / "fixtures" / "contracts" / "valid"
INVALID_DIR = REPO_ROOT / "fixtures" / "contracts" / "invalid"


# ---------------------------------------------------------------------------
# Fixture map integrity
# ---------------------------------------------------------------------------


def test_valid_fixtures_cover_representative_domains() -> None:
    """Valid fixtures span every domain area."""
    names = set(VALID_FIXTURES)
    for required in [
        "ErrorDetail",
        "SourceSystem",
        "TableContract",
        "QualityRule",
        "GeographyUnit",
        "MetricObservation",
        "SearchQuery",
        "ApprovedAnalyticalQueryRequest",
        "AuthorizationDecision",
        "ReportInput",
        "ToolRequest",
        "APIError",
    ]:
        assert required in names, f"missing representative fixture: {required}"


def test_invalid_fixtures_cover_violation_kinds() -> None:
    """Invalid fixtures cover extra field, wrong type, and missing required."""
    kinds = {kind for _m, _p, kind in INVALID_FIXTURES.values()}
    assert "extra_field" in kinds
    assert "wrong_type" in kinds
    assert "missing_required" in kinds


# ---------------------------------------------------------------------------
# In-memory validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(VALID_FIXTURES))
def test_valid_fixtures_deserialize(name: str) -> None:
    """Every valid fixture deserializes into its model without error."""
    model, payload = VALID_FIXTURES[name]
    model.model_validate(payload)


@pytest.mark.parametrize("name", sorted(INVALID_FIXTURES))
def test_invalid_fixtures_raise(name: str) -> None:
    """Every invalid fixture raises ValidationError."""
    model, payload, _kind = INVALID_FIXTURES[name]
    with pytest.raises(ValidationError):
        model.model_validate(payload)


# ---------------------------------------------------------------------------
# On-disk fixture generation and loading
# ---------------------------------------------------------------------------


def test_generate_fixtures_writes_files(tmp_path: Path) -> None:
    """generate_fixtures writes valid and invalid fixture files."""
    valid_dir = tmp_path / "valid"
    invalid_dir = tmp_path / "invalid"
    valid_paths, invalid_paths = generate_fixtures(valid_dir, invalid_dir)
    assert len(valid_paths) == len(VALID_FIXTURES)
    assert len(invalid_paths) == len(INVALID_FIXTURES)
    for path in valid_paths + invalid_paths:
        assert path.is_file()
        json.loads(path.read_text(encoding="utf-8"))


def test_iter_valid_fixtures_loads_disk(tmp_path: Path) -> None:
    """Generated valid fixtures load and deserialize from disk."""
    valid_dir = tmp_path / "valid"
    invalid_dir = tmp_path / "invalid"
    generate_fixtures(valid_dir, invalid_dir)
    loaded = iter_valid_fixtures(valid_dir)
    assert len(loaded) == len(VALID_FIXTURES)
    for _name, model, payload in loaded:
        model.model_validate(payload)


def test_iter_invalid_fixtures_load_and_raise(tmp_path: Path) -> None:
    """Generated invalid fixtures load from disk and raise ValidationError."""
    valid_dir = tmp_path / "valid"
    invalid_dir = tmp_path / "invalid"
    generate_fixtures(valid_dir, invalid_dir)
    loaded = iter_invalid_fixtures(invalid_dir)
    assert len(loaded) == len(INVALID_FIXTURES)
    for _name, model, payload, _kind in loaded:
        with pytest.raises(ValidationError):
            model.model_validate(payload)


# ---------------------------------------------------------------------------
# Committed fixture directory
# ---------------------------------------------------------------------------


def test_committed_valid_directory_has_files() -> None:
    """The committed fixtures/contracts/valid directory has JSON files."""
    assert VALID_DIR.is_dir()
    files = list(VALID_DIR.glob("*.json"))
    assert len(files) >= 20


def test_committed_invalid_directory_has_files() -> None:
    """The committed fixtures/contracts/invalid directory has JSON files."""
    assert INVALID_DIR.is_dir()
    files = list(INVALID_DIR.glob("*.json"))
    assert len(files) >= 10


def test_committed_valid_fixtures_deserialize() -> None:
    """All committed valid fixtures deserialize without error."""
    loaded = iter_valid_fixtures(VALID_DIR)
    assert len(loaded) >= 20
    for _name, model, payload in loaded:
        model.model_validate(payload)


def test_committed_invalid_fixtures_raise() -> None:
    """All committed invalid fixtures raise ValidationError."""
    loaded = iter_invalid_fixtures(INVALID_DIR)
    assert len(loaded) >= 10
    for _name, model, payload, _kind in loaded:
        with pytest.raises(ValidationError):
            model.model_validate(payload)


def test_committed_fixtures_are_canonical() -> None:
    """Committed fixture files use sorted-key canonical JSON."""
    for path in list(VALID_DIR.glob("*.json")) + list(INVALID_DIR.glob("*.json")):
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        canonical = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        assert raw == canonical, f"non-canonical fixture: {path.name}"
