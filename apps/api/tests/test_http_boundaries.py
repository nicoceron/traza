from __future__ import annotations

from fastapi.testclient import TestClient


def test_liveness_is_unauthenticated_and_echoes_safe_ids(api_bundle) -> None:
    with TestClient(api_bundle.public) as client:
        response = client.get(
            "/health/live", headers={"X-Request-ID": "request-user", "X-Trace-ID": "trace-user"}
        )
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.headers["x-request-id"] == "request-user"
    assert response.headers["x-trace-id"] == "trace-user"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_invalid_request_ids_are_replaced(api_bundle) -> None:
    with TestClient(api_bundle.public) as client:
        response = client.get("/health/live", headers={"X-Trace-ID": "../bad trace"})
    assert response.status_code == 200
    assert response.headers["x-trace-id"].startswith("trace-")


def test_missing_and_invalid_bearer_are_safe_errors(api_bundle) -> None:
    with TestClient(api_bundle.public) as client:
        missing = client.get("/v1/catalog/assets", params={"query": "dane"})
        invalid = client.get(
            "/v1/catalog/assets",
            params={"query": "dane"},
            headers={"Authorization": "Bearer invalid.token"},
        )
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "BEARER_REQUIRED"
    assert invalid.status_code == 401
    assert invalid.json()["error"]["code"] == "UNAUTHORIZED"
    assert "invalid.token" not in invalid.text


def test_authenticated_request_injects_tenant_context(api_bundle) -> None:
    with TestClient(api_bundle.public) as client:
        response = client.get(
            "/v1/catalog/assets",
            params={"query": "PIB", "limit": 4},
            headers={**api_bundle.auth, "X-Purpose-Code": "investment_analysis"},
        )
    assert response.status_code == 200
    request, context = api_bundle.catalog.last
    assert request.query == "PIB"
    assert request.limit == 4
    assert context.tenant_id == "tenant-a"
    assert context.roles == ["analyst"]
    assert context.purpose_code == "investment_analysis"


def test_nested_document_query_is_bounded_and_constructed(api_bundle) -> None:
    with TestClient(api_bundle.public) as client:
        response = client.get(
            "/v1/search/documents",
            params={
                "query": "mercado laboral",
                "mode": "fts",
                "object_types": ["study", "methodology"],
                "top_k": 5,
            },
            headers=api_bundle.auth,
        )
    assert response.status_code == 200
    request, context = api_bundle.documents.last
    assert request.filters.object_types == ["study", "methodology"]
    assert request.top_k == 5
    assert response.json()["trace_id"] == context.trace_id


def test_geography_query_parameters_are_flattened(api_bundle) -> None:
    with TestClient(api_bundle.public) as client:
        response = client.get(
            "/v1/geographies",
            params={"query": "Bogota", "schemes": ["DIVIPOLA"], "limit": 20},
            headers=api_bundle.auth,
        )
    assert response.status_code == 200
    request, _page, context = api_bundle.geographies.last
    assert request.query == "Bogota"
    assert request.schemes == ["DIVIPOLA"]
    assert context.tenant_id == "tenant-a"


def test_mutations_require_json_content_type(api_bundle) -> None:
    with TestClient(api_bundle.public) as client:
        response = client.post(
            "/v1/query", content=b"{}", headers={**api_bundle.auth, "Content-Type": "text/plain"}
        )
    assert response.status_code == 415
    assert response.json()["error"]["code"] == "JSON_CONTENT_TYPE_REQUIRED"


def test_mutations_reject_untrusted_origin(api_bundle, valid_query_body) -> None:
    with TestClient(api_bundle.public) as client:
        response = client.post(
            "/v1/query",
            json=valid_query_body,
            headers={**api_bundle.auth, "Origin": "https://evil.example"},
        )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ORIGIN_NOT_ALLOWED"


def test_mutations_reject_credential_cookies(api_bundle, valid_query_body) -> None:
    with TestClient(api_bundle.public) as client:
        response = client.post(
            "/v1/query",
            json=valid_query_body,
            headers={**api_bundle.auth, "Cookie": "session=secret"},
        )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "COOKIE_AUTH_FORBIDDEN"


def test_streamed_body_limit_is_enforced_without_content_length(api_bundle) -> None:
    def chunks():
        yield b'{"sql":"'
        yield b"x" * 2048
        yield b'"}'

    with TestClient(api_bundle.public) as client:
        response = client.post(
            "/v1/query",
            content=chunks(),
            headers={**api_bundle.auth, "Content-Type": "application/json"},
        )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "REQUEST_TOO_LARGE"


def test_missing_idempotency_is_400(api_bundle) -> None:
    with TestClient(api_bundle.public) as client:
        response = client.post(
            "/v1/cases",
            json={"title": "Case", "purpose_code": "compliance"},
            headers=api_bundle.auth,
        )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"


def test_short_idempotency_key_is_a_client_error(api_bundle) -> None:
    with TestClient(api_bundle.public) as client:
        response = client.post(
            "/v1/cases",
            json={"title": "Case", "purpose_code": "compliance"},
            headers={**api_bundle.auth, "Idempotency-Key": "short1"},
        )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"


def test_request_validation_uses_typed_envelope(api_bundle) -> None:
    with TestClient(api_bundle.public) as client:
        response = client.get(
            "/v1/catalog/assets", params={"query": "", "limit": 1000}, headers=api_bundle.auth
        )
    assert response.status_code == 422
    payload = response.json()
    assert payload["contract_version"] == "1.0"
    assert payload["error"]["code"] == "REQUEST_VALIDATION_FAILED"
    assert "input" not in payload["error"]["details"]


def test_cors_preflight_uses_exact_allowlist(api_bundle) -> None:
    with TestClient(api_bundle.public) as client:
        response = client.options(
            "/v1/query",
            headers={
                "Origin": "https://app.example.test",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "https://app.example.test"
    assert response.headers.get("access-control-allow-credentials") != "true"


def test_query_limits_are_bounded_before_service(api_bundle) -> None:
    body = {
        "sql": "SELECT 1 FROM gold.allowed",
        "parameters": {},
        "limits": {
            "max_rows": 10000,
            "max_result_bytes": 5000000,
            "timeout_seconds": 60,
            "max_threads": 4,
            "memory_limit_mb": 1024,
        },
    }
    with TestClient(api_bundle.public) as client:
        response = client.post("/v1/query", json=body, headers=api_bundle.auth)
    assert response.status_code == 200
    request, _context = api_bundle.queries.last
    assert request.limits.max_rows == 10_000
    assert request.limits.max_result_bytes == 5_000_000
    assert request.limits.timeout_seconds == 60
    assert request.limits.max_threads == 4
    assert request.limits.memory_limit_mb == 1_024
