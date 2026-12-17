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
CURRENT_PINNED_PATH = ROOT / "apps/web-contract/openapi-current.json"
CURRENT_PRODUCER_PATH = ROOT / "apps/api/openapi-current.json"


def _load(path: Path = PINNED_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_frontend_snapshot_is_byte_exact_p20_output() -> None:
    assert PINNED_PATH.read_bytes() == PRODUCER_PATH.read_bytes()
    assert hashlib.sha256(PINNED_PATH.read_bytes()).hexdigest() == (
        "f744e5c44a378a6952dde7f1a0f4bda5e0511e12135d18d6e8ee07394215414d"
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


def test_current_snapshot_is_exact_producer_output_and_preserves_frozen_r1() -> None:
    assert CURRENT_PINNED_PATH.read_bytes() == CURRENT_PRODUCER_PATH.read_bytes()
    pinned = _load()
    current = _load(CURRENT_PINNED_PATH)
    # Documented current-contract repair: the old mixed model/scalar declaration
    # required an unparseable `filters` query value. R1 file itself stays frozen.
    assert {(issue.code, issue.location) for issue in compare_openapi(pinned, current)} == {
        ("PARAMETER_REMOVED", "GET /v1/cases parameter query:filters"),
        ("SCHEMA_REMOVED", "schema CaseFilters"),
    }
    # Existing routes and every non-path section are unchanged, not just compatible.
    for path in pinned["paths"]:
        for method, operation in pinned["paths"][path].items():
            actual = copy.deepcopy(current["paths"][path][method])
            if "security" in operation:
                assert actual["security"] == [{"BearerAuth": []}, {"CustomerSession": []}]
                actual["security"] = operation["security"]
            if (path, method) == ("/v1/cases", "get"):
                assert {k: v for k, v in actual.items() if k != "parameters"} == {
                    k: v for k, v in operation.items() if k != "parameters"
                }
                parameters = current["paths"][path][method]["parameters"]
                assert {p["name"] for p in parameters if p["in"] == "query"} == {
                    "statuses",
                    "subject_type",
                    "query",
                    "limit",
                    "cursor",
                }
            else:
                assert actual == operation
    assert {key: current[key] for key in pinned if key not in {"paths", "components"}} == {
        key: value for key, value in pinned.items() if key not in {"paths", "components"}
    }
    # New typed extension models may add components; every R1 component stays exact.
    for section, values in pinned["components"].items():
        expected = {
            name: value
            for name, value in values.items()
            if not (section == "schemas" and name == "CaseFilters")
        }
        assert {name: current["components"][section][name] for name in expected} == expected


def test_current_snapshot_adds_exactly_the_declared_secured_decision_routes() -> None:
    pinned = _load()
    current = _load(CURRENT_PINNED_PATH)
    registry = {
        "routes": [
            *json.loads((ROOT / "apps/api/decision-route-registry.json").read_text())["routes"],
            *json.loads((ROOT / "apps/api/organization-route-registry.json").read_text())["routes"],
            *json.loads((ROOT / "apps/api/opportunity-route-registry.json").read_text())["routes"],
            *json.loads((ROOT / "apps/api/workflow-route-registry.json").read_text())["routes"],
            *json.loads((ROOT / "apps/api/product-route-registry.json").read_text())["routes"],
        ]
    }
    added_paths = current["paths"].keys() - pinned["paths"].keys()
    assert added_paths == {item["path"] for item in registry["routes"]}
    actual = {
        operation["operationId"]: (method.upper(), path)
        for path in added_paths
        for method, operation in current["paths"][path].items()
    }
    assert actual == {item["id"]: (item["method"], item["path"]) for item in registry["routes"]}
    for path in added_paths:
        for operation in current["paths"][path].values():
            if path.startswith("/v1/auth/") or path in {
                "/v1/billing/webhook",
                "/v1/shared/exchange",
                "/v1/submissions/exchange",
            }:
                assert "security" not in operation
            elif path.startswith("/v1/billing/"):
                assert operation["security"] == [{"CustomerSession": []}]
            elif path.startswith("/v1/shared/"):
                assert operation["security"] == [{"ReportShareSession": []}]
            elif path.startswith("/v1/submissions/"):
                # A counterparty capability session never grants workspace access.
                assert operation["security"] == [{"CounterpartySubmission": []}]
            else:
                assert operation["security"] == [{"BearerAuth": []}, {"CustomerSession": []}]
            assert "401" in operation["responses"]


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
