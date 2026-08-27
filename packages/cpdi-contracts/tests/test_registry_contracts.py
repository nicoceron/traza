"""Hash-pinned registry and public-surface tests for P01 R1."""

from __future__ import annotations

import json
import subprocess
from dataclasses import fields, is_dataclass
from pathlib import Path

import pytest
from pydantic import BaseModel, RootModel, TypeAdapter

import cpdi_contracts
from cpdi_contracts import r1

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_ROOT = REPO_ROOT / "spec" / "native-stack-r1"
TYPE_REGISTRY = json.loads((SPEC_ROOT / "TYPE_REGISTRY.json").read_text(encoding="utf-8"))
P01_ITEMS = [item for item in TYPE_REGISTRY["symbols"] if item["owner"] == "P01"]
P01_BY_NAME = {item["symbol"]: item for item in P01_ITEMS}


def test_spec_type_resolution_is_total_and_unique() -> None:
    assert TYPE_REGISTRY["counts"]["duplicates"] == 0
    assert TYPE_REGISTRY["counts"]["unresolved"] == 0
    assert TYPE_REGISTRY["duplicates"] == []
    assert TYPE_REGISTRY["unresolved"] == []


def test_generated_surface_exactly_matches_p01_registry() -> None:
    assert set(r1.PUBLIC_SYMBOLS) == set(P01_BY_NAME)
    assert len(r1.PUBLIC_SYMBOLS) == len(P01_BY_NAME) == 219
    assert set(r1.DEFINITION_HASHES) == set(P01_BY_NAME)
    for name, item in P01_BY_NAME.items():
        assert r1.DEFINITION_HASHES[name] == item["definition_sha256"]
        assert getattr(cpdi_contracts, name) is getattr(r1, name)
        assert name in cpdi_contracts.__all__


def test_removed_pre_r1_symbols_are_not_public() -> None:
    removed = {
        "ApprovedAnalyticalQueryRequest",
        "ApprovedQueryDefinition",
        "ApprovedQueryParameter",
        "BrowserClientContext",
        "BrowserLoginRequest",
        "BrowserLoginResult",
        "BrowserSessionView",
        "CreateLocalPrincipalRequest",
        "CsrfTokenResponse",
        "IpAddress",
        "LocalPrincipalRecord",
        "LogoutResponse",
        "ResolvedHttpTarget",
    }
    assert removed.isdisjoint(cpdi_contracts.__all__)


@pytest.mark.parametrize("name", sorted(r1.SERIALIZED_SYMBOLS))
def test_every_serialized_symbol_builds_json_schema(name: str) -> None:
    schema = TypeAdapter(getattr(r1, name)).json_schema(mode="serialization")
    assert isinstance(schema, dict)
    assert schema


@pytest.mark.parametrize(
    "item",
    [item for item in P01_ITEMS if item["kind"] == "dto"],
    ids=lambda item: item["symbol"],
)
def test_dto_fields_match_registry(item: dict[str, object]) -> None:
    contract = getattr(r1, str(item["symbol"]))
    expected = list(dict.fromkeys(item["fields"]))
    if isinstance(contract, type) and issubclass(contract, BaseModel):
        actual = list(contract.model_fields)
        assert all(name in actual for name in expected)
        assert [name for name in actual if name in expected] == expected
        if not issubclass(contract, RootModel):
            assert contract.model_config.get("extra") == "forbid"
        assert contract.model_config.get("frozen") is True
    elif is_dataclass(contract):
        assert [field.name for field in fields(contract)] == expected


def test_generated_contract_file_is_current() -> None:
    result = subprocess.run(
        ["uv", "run", "python", "scripts/generate_r1_contracts.py", "--check"],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_spec_registries_are_current() -> None:
    result = subprocess.run(
        ["uv", "run", "python", "build_spec_registries.py", "--check"],
        cwd=SPEC_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
