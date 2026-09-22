"""Public role guards and signed scheduler boundary use the actual applications."""

from dataclasses import replace

from fastapi.testclient import TestClient
from test_service_account_routes import manager_headers
from test_webhook_delivery import setup_service

from cpdi_api import CallbackSigner, create_app, create_internal_callback_app
from cpdi_contracts import canonical_json_dumps


def test_public_webhooks_are_tenant_scoped_typed_and_secret_once(api_bundle):
    service, work, _ = setup_service(api_bundle)
    services = replace(api_bundle.services, webhooks=service)
    auth = manager_headers(api_bundle)
    body = {
        "case_id": work.case_id,
        "endpoint_key": "receiver",
        "title": "Test receiver",
        "acknowledged": True,
    }
    with TestClient(create_app(api_bundle.settings, services)) as client:
        assert client.get("/v1/webhooks", headers=api_bundle.auth).status_code == 403
        assert client.get("/v1/webhooks?unknown=1", headers=auth).status_code == 400
        assert client.get("/v1/webhooks?limit=1&limit=2", headers=auth).status_code == 400
        assert client.get("/v1/webhooks?limit=101", headers=auth).status_code == 422
        created = client.post(
            "/v1/webhooks", json=body, headers={**auth, "Idempotency-Key": "hook-api-create"}
        )
        assert created.status_code == 201, created.text
        value = created.json()
        secret = value["signing_secret"]
        assert secret.startswith("whsec_")
        replay = client.post(
            "/v1/webhooks", json=body, headers={**auth, "Idempotency-Key": "hook-api-create"}
        )
        assert replay.status_code == 409 and secret not in replay.text
        record = client.get("/v1/webhooks/operations/hook-api-create", headers=auth)
        assert (
            record.status_code == 200
            and record.json() == value["subscription"]
            and secret not in record.text
        )
        assert secret not in client.get("/v1/webhooks", headers=auth).text
        assert secret not in str(api_bundle.logger.events)
        assert client.post("/internal/v1/webhooks:due", json={}).status_code == 404
        schema = client.app.openapi()
        assert (
            "$ref"
            in schema["paths"]["/v1/webhooks"]["post"]["responses"]["201"]["content"][
                "application/json"
            ]["schema"]
        )


def test_internal_poll_requires_signature_and_rejects_tenant_proxy(api_bundle):
    service, _, _ = setup_service(api_bundle)
    api_bundle.state.register_internal_service("dagster-callback")
    services = replace(api_bundle.services, webhooks=service)
    path = "/internal/v1/webhooks:due"
    signer = CallbackSigner(api_bundle.callback_secret.get_secret_value().encode())
    with TestClient(create_internal_callback_app(api_bundle.settings, services)) as client:
        assert client.post(path, json={}).status_code == 422
        assert (
            client.post(
                path,
                json={},
                headers={"X-CPDI-Run-Id": "hook-test-run", "X-CPDI-Internal-Signature": "invalid"},
            ).status_code
            == 401
        )
        for payload, expected in (
            ({"limit": 1}, 200),
            ({"limit": 1, "tenant_id": "tenant-a"}, 422),
            ({"limit": 11}, 422),
        ):
            body = canonical_json_dumps(payload).encode()
            signature = signer.sign("hook-test-run", "POST", path, body)
            response = client.post(
                path,
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-CPDI-Internal-Signature": signature,
                    "X-CPDI-Run-ID": "hook-test-run",
                },
            )
            assert response.status_code == expected, response.text
        assert client.get("/v1/webhooks").status_code == 404
