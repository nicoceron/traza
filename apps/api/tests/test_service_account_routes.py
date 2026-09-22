"""Customer service credentials traverse actual API authorization and state."""

from fastapi.testclient import TestClient
from test_identity_routes import (
    ORIGIN,
    identity_app,  # noqa: F401 - fixture registration
    start_login,
)

from cpdi_contracts import CreateApiClientRequest, MutationContext


def manager_headers(bundle):
    context = MutationContext(
        trace_id="service-account-test",
        tenant_id="tenant-a",
        principal_id="admin-a",
        purpose_code="isolated_test",
        idempotency_key="service-account-manager",
    )
    with bundle.state.write(context) as session:
        manager = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a",
                display_name="Isolated account manager",
                roles=["workspace_admin"],
            ),
            context,
        )
    return {"Authorization": "Bearer " + manager.bearer_token.get_secret_value()}


def test_issuance_secret_once_actual_scope_receipt_and_revocation(api_bundle):
    auth = manager_headers(api_bundle)
    body = {
        "display_name": "Case status integration",
        "scopes": ["case:read"],
        "expires_in_days": 1,
        "reason": "Read approved organization case status",
    }
    with TestClient(api_bundle.public, base_url="https://api.example.test") as client:
        denied = client.post(
            "/v1/service-accounts",
            json=body,
            headers={**api_bundle.auth, "Idempotency-Key": "denied-service-account"},
        )
        assert denied.status_code == 403
        headers = {**auth, "Idempotency-Key": "issued-service-account"}
        created = client.post("/v1/service-accounts", json=body, headers=headers)
        assert created.status_code == 201, created.text
        result = created.json()
        token = result["bearer_token"]
        account_id = result["receipt"]["account"]["api_client_id"]
        replay = client.post("/v1/service-accounts", json=body, headers=headers)
        assert replay.status_code == 200 and replay.json()["bearer_token"] is None
        receipt = client.get("/v1/service-account-operations/issued-service-account", headers=auth)
        assert receipt.status_code == 200 and "bearer_token" not in receipt.text
        assert receipt.json()["account"]["api_client_id"] == account_id
        service = {"Authorization": "Bearer " + token}
        assert client.get("/v1/cases", headers=service).status_code == 200
        assert client.get("/v1/service-accounts", headers=service).status_code == 403
        assert (
            client.post(
                "/v1/cases",
                json={"title": "Disallowed", "purpose_code": "test"},
                headers={**service, "Idempotency-Key": "disallowed-create-case"},
            ).status_code
            == 403
        )
        listing = client.get("/v1/service-accounts?limit=1&offset=0", headers=auth)
        assert listing.status_code == 200 and len(listing.json()) == 1 and token not in listing.text
        assert client.get("/v1/service-accounts?limit=101", headers=auth).status_code == 422
        revoke = client.post(
            f"/v1/service-accounts/{account_id}/revoke",
            json={"reason": "Integration is no longer needed"},
            headers={**auth, "Idempotency-Key": "revoked-service-account"},
        )
        assert revoke.status_code == 200 and not revoke.json()["account"]["usable"]
        assert client.get("/v1/cases", headers=service).status_code == 401


def test_api_rejects_privilege_expiry_and_scope_prerequisite_errors(api_bundle):
    auth = manager_headers(api_bundle)
    with TestClient(api_bundle.public, base_url="https://api.example.test") as client:
        for scopes, days in (
            (["*"], 1),
            (["membership:manage"], 1),
            (["case:write"], 1),
            (["case:read"], 91),
        ):
            value = client.post(
                "/v1/service-accounts",
                headers={**auth, "Idempotency-Key": "invalid-service-account"},
                json={
                    "display_name": "Invalid account",
                    "scopes": scopes,
                    "expires_in_days": days,
                    "reason": "Validate rejected scopes and expiry",
                },
            )
            assert value.status_code == 422
        assert client.get("/v1/service-accounts", headers=auth).json() == []


def test_customer_cookie_issuance_requires_csrf_and_origin(request):
    client, invitation, flow, bundle = request.getfixturevalue("identity_app")
    state = start_login(client, invitation, flow)
    callback = client.get(
        "/v1/auth/callback",
        params={"code": "isolated-code", "state": state},
        follow_redirects=False,
    )
    assert callback.status_code == 303
    csrf = client.get("/v1/auth/session").json()["csrf_token"]
    body = {
        "display_name": "Customer case integration",
        "scopes": ["case:read"],
        "expires_in_days": 2,
        "reason": "Read customer case status from approved system",
    }
    headers = {"Origin": ORIGIN, "Idempotency-Key": "customer-service-issue"}
    assert client.post("/v1/service-accounts", json=body, headers=headers).status_code == 403
    headers["X-CSRF-Token"] = csrf
    assert (
        client.post(
            "/v1/service-accounts", json=body, headers={**headers, "Origin": "https://evil.test"}
        ).status_code
        == 403
    )
    result = client.post("/v1/service-accounts", json=body, headers=headers)
    assert result.status_code == 201, result.text
    assert result.json()["bearer_token"] not in str(bundle.logger.events)
    assert client.get("/v1/service-accounts?unknown=value").status_code == 400
    assert client.get("/v1/service-accounts?limit=1&limit=2").status_code == 400
