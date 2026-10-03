"""No external traffic: real signatures, DNS pinning, transport limits and vault scope."""

import asyncio
import base64
import hashlib
import hmac
import json
from datetime import UTC, date, datetime

import httpx
import pytest
from cryptography.fernet import Fernet

from cpdi_api.webhook_delivery import (
    WebhookSender,
    WebhookService,
    endpoint_parts,
    load_webhook_service,
    public_addresses,
)
from cpdi_contracts import Conflict, MutationContext, canonical_json_hash
from cpdi_contracts.webhooks import CreateWebhook, HookClaim
from cpdi_contracts.workflows import (
    CreateWorkRequest,
    UpdateWorkRequest,
    WorkContent,
    WorkEvidence,
    WorkScope,
)


def hook_claim():
    return HookClaim(
        delivery_id="delivery_12345678",
        subscription_id="hook_12345678",
        tenant_id="tenant-a",
        case_id="case-one",
        attempt=1,
        lease_token="lease-one",  # noqa: S106 - isolated opaque fixture
        event_id="evt_" + "a" * 40,
        endpoint_key="receiver",
        endpoint_url="https://receiver.example.com/events",
        sealed_secret="ciphertext",  # noqa: S106 - isolated opaque fixture
        payload='{"type":"case.revision.changed"}',
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://receiver.example.com/",
        "https://127.0.0.1/",
        "https://user:pass@receiver.example.com/",
        "https://receiver.example.com:8443/",
        "https://receiver.example.com/?token=x",
        "https://receiver.example.com/#x",
        "https://receiver.local/",
        "https://receiver.example.com/\r\nX:x",
    ],
)
def test_endpoint_policy_fails_closed(url):
    with pytest.raises(ValueError):
        endpoint_parts(url)


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "169.254.169.254",
        "10.0.0.1",
        "::1",
        "::ffff:8.8.8.8",
        "64:ff9b::a00:1",
        "2002:0808:0808::1",
        "224.0.0.1",
    ],
)
def test_dns_rejects_special_ranges_even_mixed_with_public(address):
    with pytest.raises(ValueError):
        public_addresses(["8.8.8.8", address])


def test_signs_exact_bytes_pins_dns_and_does_not_follow_redirects():
    key = b"k" * 32
    secret = "whsec_" + base64.b64encode(key).decode()
    requests = []
    checks = []

    async def resolver(host):
        assert host == "receiver.example.com"
        return ["8.8.8.8"]

    async def authorize():
        checks.append(True)

    def handler(request):
        requests.append(request)
        assert request.url.host == "8.8.8.8"
        assert request.headers["host"] == "receiver.example.com"
        assert request.extensions["sni_hostname"] == "receiver.example.com"
        expected = base64.b64encode(
            hmac.new(
                key, b"evt_" + b"a" * 40 + b".1000." + request.content, hashlib.sha256
            ).digest()
        ).decode()
        assert request.headers["webhook-signature"] == "v1," + expected
        return httpx.Response(
            302,
            headers={"Location": "http://127.0.0.1/private"},
            stream=httpx.ByteStream(b"ignored"),
        )

    sender = WebhookSender(
        resolver=resolver, transport=httpx.MockTransport(handler), now=lambda: 1000
    )
    result = asyncio.run(sender.send(hook_claim(), secret, authorize))
    assert result.http_status == 302 and not result.retryable and not result.accepted
    assert len(requests) == len(checks) == 1


def test_dns_rebinding_or_revocation_never_reaches_transport():
    async def resolver(_):
        return ["8.8.8.8", "127.0.0.1"]

    async def authorize():
        raise AssertionError("Private addresses cannot reach authorization")

    def handler(_):
        raise AssertionError("Must not send")

    result = asyncio.run(
        WebhookSender(resolver=resolver, transport=httpx.MockTransport(handler)).send(
            hook_claim(), "unused", authorize
        )
    )
    assert result.error_code == "WEBHOOK_ENDPOINT_REJECTED"


def test_response_body_bound_preserves_proven_http_acceptance():
    async def resolver(_):
        return ["8.8.8.8"]

    async def authorize():
        return True

    class Chunks(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(100):
                yield b"x" * 4096

    sender = WebhookSender(
        resolver=resolver,
        transport=httpx.MockTransport(lambda _: httpx.Response(204, stream=Chunks())),
    )
    result = asyncio.run(
        sender.send(hook_claim(), "whsec_" + base64.b64encode(b"k" * 32).decode(), authorize)
    )
    assert (
        result.accepted and result.error_code == "WEBHOOK_RESPONSE_BOUND" and not result.retryable
    )


def setup_service(bundle):
    ctx = MutationContext(
        trace_id="webhook-test",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="test",
        idempotency_key="webhook-test-case",
    )
    payload = {"fixture": True}
    with bundle.state.write(ctx) as session:
        work = session.workflows.create(
            CreateWorkRequest(
                kind="relationship",
                title="Isolated case",
                candidate_ids=["company-candidate-" + "a" * 64],
                content=WorkContent(
                    owner="admin-a",
                    scope=WorkScope(
                        question="Review", geography="National", as_of=date(2026, 8, 27)
                    ),
                ),
            ),
            [
                WorkEvidence(
                    evidence_id="test",
                    kind="directory",
                    source_identity="test",
                    source_revision="r1",
                    observed_at=datetime(2026, 8, 27, tzinfo=UTC),
                    complete=True,
                    payload=payload,
                    sha256=canonical_json_hash(payload),
                )
            ],
            ctx,
        )
    service = WebhookService(
        bundle.state,
        {"tenant-a": {"receiver": "https://receiver.example.com/events"}},
        Fernet(Fernet.generate_key()),
    )
    return service, work, ctx.model_copy(update={"idempotency_key": "webhook-test-create"})


def test_service_replay_never_returns_a_new_unbound_secret(api_bundle):
    service, work, ctx = setup_service(api_bundle)
    body = CreateWebhook(
        case_id=work.case_id, endpoint_key="receiver", title="Isolated endpoint", acknowledged=True
    )
    first = service.create(body, ctx)
    with pytest.raises(Conflict, match="already issued"):
        service.create(body, ctx)
    with api_bundle.state._database.connection() as db:
        dump = "".join(db.iterdump())
        assert first.signing_secret.get_secret_value() not in dump
    with api_bundle.state.read(ctx) as session:
        value = session.webhooks.operation(ctx.idempotency_key, ctx)
        assert value["subscription_id"] == first.subscription.subscription_id
        assert "signing_secret" not in value and "sealed_secret" not in value


def test_actual_revision_executes_once_outside_write_transaction(api_bundle):
    service, work, ctx = setup_service(api_bundle)
    created = service.create(
        CreateWebhook(
            case_id=work.case_id,
            endpoint_key="receiver",
            title="Isolated endpoint",
            acknowledged=True,
        ),
        ctx,
    )
    changed = work.content.model_copy(deep=True)
    changed.note = "Private note must never be delivered"
    update = ctx.model_copy(update={"idempotency_key": "event-source-update"})
    with api_bundle.state.write(update) as session:
        session.workflows.update(
            work.case_id, UpdateWorkRequest(expected_revision=1, content=changed), update
        )
    scheduler = ctx.model_copy(
        update={
            "principal_id": "dagster-callback",
            "tenant_id": None,
            "idempotency_key": "webhook-execute-test",
        }
    )
    with api_bundle.state.write(scheduler) as session:
        ticket = session.webhooks.due(scheduler).items[0]
    calls = []

    async def resolver(_):
        return ["8.8.8.8"]

    def handler(request):
        calls.append(request)
        # Proves the external-send phase holds no SQLite write lock.
        with api_bundle.state.write(ctx) as session:
            assert session.webhooks.subscription(created.subscription.subscription_id, ctx)
        assert b"Private note" not in request.content
        return httpx.Response(204, stream=httpx.ByteStream(b""))

    service.sender = WebhookSender(resolver=resolver, transport=httpx.MockTransport(handler))
    first = asyncio.run(service.execute(ticket, scheduler))
    assert first.state == "delivered"
    assert asyncio.run(service.execute(ticket, scheduler)) == first and len(calls) == 1


def test_runtime_requires_common_secret_file_safeguards(tmp_path):
    path = tmp_path / "key"
    path.write_bytes(Fernet.generate_key())
    path.chmod(0o600)
    allow = tmp_path / "endpoints.json"
    allow.write_text(
        json.dumps(
            {
                "version": 1,
                "tenants": {"tenant-a": {"receiver": "https://receiver.example.com/events"}},
            }
        )
    )
    # The allowlist safeguard is mode-based, so set the mode rather than inherit
    # the runner's umask (0002 on Ubuntu hosts such as Pegasus makes it 0664).
    allow.chmod(0o644)
    env = {"CPDI_WEBHOOK_ENDPOINTS_FILE": str(allow), "CPDI_WEBHOOK_VAULT_KEY_FILE": str(path)}
    assert load_webhook_service(object(), {}) is None
    assert load_webhook_service(object(), env).configuration("tenant-b")["endpoints"] == []
    allow.chmod(0o664)
    with pytest.raises(ValueError, match="WEBHOOK_ALLOWLIST_FILE_INVALID"):
        load_webhook_service(object(), env)
    allow.chmod(0o644)
    path.chmod(0o644)
    with pytest.raises(ValueError):
        load_webhook_service(object(), env)
