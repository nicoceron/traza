"""Pinned P20 OpenAPI and conservative compatibility tests."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

from web_contract import compare_openapi

ROOT = Path(__file__).resolve().parents[3]
PINNED_PATH = ROOT / "apps/web-contract/openapi-v1.json"
PRODUCER_PATH = ROOT / "apps/api/openapi-v1.json"


def _load(path: Path = PINNED_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_frontend_snapshot_is_byte_exact_p20_output() -> None:
    assert PINNED_PATH.read_bytes() == PRODUCER_PATH.read_bytes()
    assert hashlib.sha256(PINNED_PATH.read_bytes()).hexdigest() == (
        "05ae972d3442e2c0c75b17d828e9c6772b9b250f912853513e3a84c331e9e65b"
    )


def test_pinned_snapshot_has_exact_27_public_operations() -> None:
    openapi = _load()
    operations = {
        operation["operationId"]
        for path_item in openapi["paths"].values()
        for method, operation in path_item.items()
        if method in {"get", "post", "put", "patch", "delete"}
    }
    registry = json.loads(
        (ROOT / "spec/native-stack-r1/API_ROUTE_REGISTRY.json").read_text(encoding="utf-8")
    )
    expected = {item["id"] for item in registry["routes"] if item["openapi"]}
    assert operations == expected
    assert len(operations) == 27
    assert all(not path.startswith("/internal/") for path in openapi["paths"])


def test_current_snapshot_is_compatible_with_itself() -> None:
    pinned = _load()
    assert compare_openapi(pinned, pinned) == ()


def test_removed_route_is_breaking() -> None:
    pinned = _load()
    current = copy.deepcopy(pinned)
    del current["paths"]["/v1/metrics"]
    issues = compare_openapi(pinned, current)
    assert any(item.code == "PATH_REMOVED" and item.location == "/v1/metrics" for item in issues)


def test_changed_parameter_schema_is_breaking() -> None:
    pinned = _load()
    current = copy.deepcopy(pinned)
    operation = current["paths"]["/v1/catalog/assets"]["get"]
    operation["parameters"][0]["schema"] = {"type": "integer"}
    assert any(item.code == "PARAMETER_SCHEMA_CHANGED" for item in compare_openapi(pinned, current))


def test_removed_or_changed_schema_property_is_breaking() -> None:
    pinned = _load()
    current = copy.deepcopy(pinned)
    schemas = current["components"]["schemas"]
    target_name = next(name for name, schema in schemas.items() if schema.get("properties"))
    target_property = next(iter(schemas[target_name]["properties"]))
    del schemas[target_name]["properties"][target_property]
    issues = compare_openapi(pinned, current)
    assert any(item.code == "PROPERTY_REMOVED" for item in issues)


def test_new_path_and_optional_property_are_non_breaking() -> None:
    pinned = _load()
    current = copy.deepcopy(pinned)
    current["paths"]["/v2/future"] = {"get": {"operationId": "future", "responses": {}}}
    target_name = next(
        name
        for name, schema in current["components"]["schemas"].items()
        if schema.get("type") == "object"
    )
    current["components"]["schemas"][target_name].setdefault("properties", {})["future"] = {
        "type": "string"
    }
    assert compare_openapi(pinned, current) == ()
