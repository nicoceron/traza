from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

from fastapi.testclient import TestClient

from cpdi_api import CallbackSigner, export_openapi

ROOT = Path(__file__).resolve().parents[3]


def test_public_routes_exactly_match_frozen_registry(api_bundle) -> None:
    registry = json.loads((ROOT / "spec/native-stack-r1/API_ROUTE_REGISTRY.json").read_text())
    expected = {
        item["id"]: (item["method"], item["path"]) for item in registry["routes"] if item["openapi"]
    }
    extension = json.loads((ROOT / "apps/api/decision-route-registry.json").read_text())
    expected.update({item["id"]: (item["method"], item["path"]) for item in extension["routes"]})
    organization = json.loads((ROOT / "apps/api/organization-route-registry.json").read_text())
    expected.update({item["id"]: (item["method"], item["path"]) for item in organization["routes"]})
    opportunity = json.loads((ROOT / "apps/api/opportunity-route-registry.json").read_text())
    expected.update({item["id"]: (item["method"], item["path"]) for item in opportunity["routes"]})
    workflow = json.loads((ROOT / "apps/api/workflow-route-registry.json").read_text())
    expected.update({item["id"]: (item["method"], item["path"]) for item in workflow["routes"]})
    product = json.loads((ROOT / "apps/api/product-route-registry.json").read_text())
    expected.update({item["id"]: (item["method"], item["path"]) for item in product["routes"]})
    actual = {
        route.operation_id: (next(iter(route.methods)), route.path)
        for route in api_bundle.public.routes
    }
    assert actual == expected
    assert len(actual) == 45 + len(workflow["routes"]) + len(product["routes"])


def test_private_routes_exactly_match_non_public_registry(api_bundle) -> None:
    registry = json.loads((ROOT / "spec/native-stack-r1/API_ROUTE_REGISTRY.json").read_text())
    expected = {
        item["id"]: (item["method"], item["path"])
        for item in registry["routes"]
        if not item["openapi"]
    }
    product = json.loads((ROOT / "apps/api/internal-product-route-registry.json").read_text())
    expected.update({item["id"]: (item["method"], item["path"]) for item in product["routes"]})
    actual = {
        route.operation_id: (next(iter(route.methods)), route.path)
        for route in api_bundle.internal.routes
    }
    assert actual == expected
    assert api_bundle.internal.openapi()["paths"] == {}


def test_deterministic_openapi_export(api_bundle, tmp_path: Path) -> None:
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    digest_one = export_openapi(api_bundle.public, first)
    digest_two = export_openapi(api_bundle.public, second)
    assert digest_one == digest_two
    assert first.read_bytes() == second.read_bytes()
    assert hashlib.sha256(first.read_bytes()).hexdigest() == digest_one
    schema = json.loads(first.read_text())
    assert schema["info"]["version"] == "1.0.0"
    assert "/internal/health/details" not in schema["paths"]


def test_openapi_has_typed_errors_and_bearer_security(api_bundle) -> None:
    schema = api_bundle.public.openapi()
    operation = schema["paths"]["/v1/catalog/assets"]["get"]
    assert operation["security"] == [{"BearerAuth": []}, {"CustomerSession": []}]
    assert operation["responses"]["401"]["content"]["application/json"]["schema"]
    assert "ErrorEnvelope" in schema["components"]["schemas"]


def test_api_module_never_imports_storage_or_engines() -> None:
    forbidden = {"sqlite3", "duckdb", "lance", "lancedb", "cpdi_object_store", "cpdi_lakehouse"}
    for path in (ROOT / "apps/api/src/cpdi_api").glob("*.py"):
        tree = ast.parse(path.read_text())
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        assert imported.isdisjoint(forbidden), (path, imported.intersection(forbidden))


def test_callback_signatures_are_path_method_body_and_run_bound() -> None:
    signer = CallbackSigner(b"s" * 32)
    body = b'{"a":1}'
    signature = signer.sign("run-1", "POST", "/internal/a", body)
    signer.verify(signature, "run-1", "POST", "/internal/a", body)
    for changed in (
        ("run-2", "POST", "/internal/a", body),
        ("run-1", "GET", "/internal/a", body),
        ("run-1", "POST", "/internal/b", body),
        ("run-1", "POST", "/internal/a", b'{"a":2}'),
    ):
        try:
            signer.verify(signature, *changed)
        except Exception as error:
            assert error.to_error_detail().code == "SIGNATURE_INVALID"
        else:
            raise AssertionError("modified callback was accepted")


def test_public_and_internal_apps_do_not_mount_each_other(api_bundle) -> None:
    public_paths = {route.path for route in api_bundle.public.routes}
    private_paths = {route.path for route in api_bundle.internal.routes}
    assert not any(path.startswith("/internal/") for path in public_paths)
    assert not any(path.startswith("/v1/") for path in private_paths)


def test_no_swagger_or_redoc_surface(api_bundle) -> None:
    with TestClient(api_bundle.public) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/redoc").status_code == 404
        assert client.get("/openapi.json").status_code == 404
