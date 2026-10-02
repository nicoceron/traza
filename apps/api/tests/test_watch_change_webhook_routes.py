"""Actual watch history/outbox API and signed sender, with a mocked network transport."""

import asyncio
import base64
import hashlib
import hmac
from dataclasses import replace
from datetime import timedelta

import httpx
from fastapi.testclient import TestClient
from test_service_account_routes import manager_headers
from test_webhook_delivery import setup_service
from tests.e2e.test_policy_source_selection import case_with_policy, context

from cpdi_api import create_app
from cpdi_api.webhook_delivery import WebhookSender
from cpdi_contracts import canonical_json_hash
from cpdi_contracts.repeated_work import RefreshResult, SnapshotCollection, WatchContent
from cpdi_contracts.webhooks import CreateWebhook


def changed(bundle):
    service, _, ctx = setup_service(bundle)
    case = case_with_policy(bundle.state)
    created = service.create(
        CreateWebhook(
            case_id=case.case_id,
            endpoint_key="receiver",
            title="Meaningful fixture",
            acknowledged=True,
            event_type="watch.change.detected",
        ),
        ctx,
    )
    ctx = context("watch-hook-create")
    with bundle.state.write(ctx) as session:
        watch = session.repeated_work.create_watch(
            WatchContent(
                title="Isolated watch",
                case_id=case.case_id,
                owner="admin-a",
                policy_version=case.content.scope.policy_version,
                interval_hours=1,
                freshness_hours=2,
            ),
            ctx,
        )
    for index in range(2):
        bundle.state._clock.value += timedelta(hours=2)
        ctx = context(f"watch-hook-run-{index}")
        with bundle.state.write(ctx) as session:
            lease = session.repeated_work.claim_watch(watch.watch_id, ctx)
        observed = RefreshResult(
            case_id=case.case_id,
            case_revision=case.revision,
            observed_at=bundle.state._clock.now_utc(),
            policy_version=case.content.scope.policy_version,
            source_calls=0,
            collections=[
                SnapshotCollection(
                    source_identity="test",
                    comparison_key="test",
                    revision=str(index),
                    accepted=True,
                    complete=True,
                    records={"private-native": canonical_json_hash(index)},
                )
            ],
        )
        with bundle.state.write(ctx) as session:
            session.repeated_work.complete_watch(lease, observed, None, ctx)
    with bundle.state.read(ctx) as session:
        delivery = session.webhooks.deliveries(ctx)[0]
    return service, delivery, created.signing_secret.get_secret_value()


def test_scoped_change_delivery_api_and_identical_signed_retries(api_bundle):
    service, delivery, secret = changed(api_bundle)
    auth = manager_headers(api_bundle)
    path = f"/v1/webhooks/changes/{delivery.change.change_id}/deliveries"
    with TestClient(
        create_app(api_bundle.settings, replace(api_bundle.services, webhooks=service))
    ) as client:
        response = client.get(path, headers=auth)
        assert response.status_code == 200, response.text
        assert response.json() == [delivery.model_dump(mode="json")]
        assert response.headers["cache-control"] == "no-store, private"
        assert client.get(path, headers=api_bundle.auth).status_code == 403
        assert client.get(path + "?limit=1&limit=2", headers=auth).status_code == 400
        assert client.get(path + "?unknown=1", headers=auth).status_code == 400
        assert client.get(path + "?limit=101", headers=auth).status_code == 422
        assert client.get(path + f"?after={delivery.delivery_id}", headers=auth).json() == []
        assert (
            client.get(path.replace(delivery.change.change_id, "missing"), headers=auth).status_code
            == 404
        )
    calls = []

    async def resolver(_host):
        return ["8.8.8.8"]

    def transport(request):
        calls.append(request)
        expected = base64.b64encode(
            hmac.new(
                base64.b64decode(secret.removeprefix("whsec_")),
                f"{request.headers['webhook-id']}.{request.headers['webhook-timestamp']}.".encode()
                + request.content,
                hashlib.sha256,
            ).digest()
        ).decode()
        assert request.headers["webhook-signature"] == "v1," + expected
        assert hashlib.sha256(request.content).hexdigest() == delivery.payload_sha256
        assert b"private-native" not in request.content
        return httpx.Response(503 if len(calls) == 1 else 204, stream=httpx.ByteStream(b""))

    service.sender = WebhookSender(
        resolver=resolver, transport=httpx.MockTransport(transport), now=lambda: len(calls) + 1000
    )
    ctx = context("hook-dispatch").model_copy(
        update={"principal_id": "dagster-callback", "tenant_id": None}
    )
    for expected in ["pending", "delivered"]:
        with api_bundle.state.write(ctx) as session:
            ticket = session.webhooks.due(ctx).items[0]
        assert asyncio.run(service.execute(ticket, ctx)).state == expected
        assert asyncio.run(service.execute(ticket, ctx)).state == expected
        api_bundle.state._clock.value += timedelta(seconds=61)
    assert len(calls) == 2 and calls[0].content == calls[1].content
    assert calls[0].headers["webhook-id"] == calls[1].headers["webhook-id"] == delivery.event_id
    assert calls[0].headers["webhook-timestamp"] != calls[1].headers["webhook-timestamp"]


def test_operation_absence_has_distinct_code_from_hidden_delivery(api_bundle):
    service, _delivery, _ = changed(api_bundle)
    auth = manager_headers(api_bundle)
    with TestClient(
        create_app(api_bundle.settings, replace(api_bundle.services, webhooks=service))
    ) as client:
        response = client.get("/v1/webhooks/operations/unadmitted-key", headers=auth)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "WEBHOOK_OPERATION_NOT_FOUND"
        response = client.get("/v1/webhooks/deliveries/absent", headers=auth)
        assert response.status_code == 404 and response.json()["error"]["code"] == "NOT_FOUND"
