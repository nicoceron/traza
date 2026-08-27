"""Deterministic schema and golden-fixture coverage for every R1 wire type."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from cpdi_contracts import r1
from cpdi_contracts.fixtures import iter_invalid_fixtures, iter_valid_fixtures
from cpdi_contracts.schema_export import (
    generate_arrow_schemas,
    generate_json_schemas,
    json_schema_directory_hash,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
VALID_DIR = REPO_ROOT / "fixtures" / "contracts" / "valid"
INVALID_DIR = REPO_ROOT / "fixtures" / "contracts" / "invalid"
SCHEMA_DIR = REPO_ROOT / "contracts" / "jsonschema"
VALID_CASES = list(iter_valid_fixtures(VALID_DIR))
INVALID_CASES = list(iter_invalid_fixtures(INVALID_DIR))


def test_fixture_inventory_covers_the_registry() -> None:
    assert {name for name, _contract, _payload in VALID_CASES} == set(r1.SERIALIZED_SYMBOLS)
    assert len(VALID_CASES) == 207
    assert len(INVALID_CASES) == 206


@pytest.mark.parametrize(
    ("name", "contract", "payload"),
    VALID_CASES,
    ids=[case[0] for case in VALID_CASES],
)
def test_valid_fixture_round_trips(name: str, contract: object, payload: object) -> None:
    adapter = TypeAdapter(contract)
    parsed = adapter.validate_python(payload)
    serialized = adapter.dump_json(parsed)
    assert adapter.validate_json(serialized) is not None, name


@pytest.mark.parametrize(
    ("name", "contract", "payload", "kind"),
    INVALID_CASES,
    ids=[case[0] for case in INVALID_CASES],
)
def test_invalid_fixture_is_rejected(
    name: str,
    contract: object,
    payload: object,
    kind: str,
) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(contract).validate_python(payload)
    assert name and kind


def test_checked_in_json_schemas_are_complete_and_deterministic(tmp_path: Path) -> None:
    generated = generate_json_schemas(tmp_path / "jsonschema")
    checked_in = {path.stem: path for path in SCHEMA_DIR.glob("*.json")}
    assert set(generated) == set(checked_in) == set(r1.SERIALIZED_SYMBOLS)
    for name, path in generated.items():
        assert json.loads(path.read_text(encoding="utf-8")) == json.loads(
            checked_in[name].read_text(encoding="utf-8")
        )
    assert json_schema_directory_hash(path.parent) == json_schema_directory_hash(SCHEMA_DIR)


def test_arrow_exports_are_byte_deterministic(tmp_path: Path) -> None:
    first = generate_arrow_schemas(tmp_path / "first")
    second = generate_arrow_schemas(tmp_path / "second")
    assert set(first) == set(second)
    for name in first:
        assert first[name].read_bytes() == second[name].read_bytes()
