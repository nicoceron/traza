"""Dedicated Standard Webhooks sender under the additive P20 network contract."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import stat
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken
from starlette.concurrency import run_in_threadpool

from cpdi_config import read_secret_file, register_secret
from cpdi_contracts import ContractViolation, Forbidden, NotFound, Unauthorized
from cpdi_contracts.webhooks import HookClaim, HookOutcome, WebhookSecretOnce


def endpoint_parts(url):
    if not isinstance(url, str) or not 1 <= len(url) <= 2048 or not url.isascii():
        raise ValueError("WEBHOOK_ENDPOINT_INVALID")
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or parts.port not in (None, 443)
        or any(ord(char) < 33 for char in url)
        or "\\" in url
        or not re.fullmatch(
            r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+",
            parts.hostname,
        )
    ):
        raise ValueError("WEBHOOK_ENDPOINT_INVALID")
    try:
        ipaddress.ip_address(parts.hostname)
    except ValueError:
        pass
    else:
        raise ValueError("WEBHOOK_ENDPOINT_IP_LITERAL")
    if parts.hostname.endswith((".localhost", ".local", ".internal", ".test", ".invalid")):
        raise ValueError("WEBHOOK_ENDPOINT_PRIVATE")
    return parts


def public_addresses(addresses):
    if not addresses or len(addresses) > 16:
        raise ValueError("WEBHOOK_DNS_BOUND")
    checked = []
    for text in addresses:
        address = ipaddress.ip_address(text)
        if (
            not address.is_global
            or (address.version == 6 and address not in ipaddress.ip_network("2000::/3"))
            or address.is_multicast
            or address.is_reserved
            or getattr(address, "ipv4_mapped", None) is not None
            or getattr(address, "sixtofour", None) is not None
            or getattr(address, "teredo", None) is not None
        ):
            raise ValueError("WEBHOOK_DNS_PRIVATE")
        checked.append(str(address))
    return sorted(set(checked))


async def resolve_addresses(host):
    values = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return [value[4][0] for value in values]


def standard_headers(secret, event_id, timestamp, body):
    if not re.fullmatch(r"evt_[a-f0-9]{40}", event_id) or not isinstance(timestamp, int):
        raise ValueError("WEBHOOK_SIGNATURE_METADATA_INVALID")
    key = base64.b64decode(secret.removeprefix("whsec_"), validate=True)
    if not secret.startswith("whsec_") or len(key) != 32:
        raise ValueError("WEBHOOK_SIGNING_KEY_INVALID")
    message = event_id.encode() + b"." + str(timestamp).encode() + b"." + body
    signature = base64.b64encode(hmac.new(key, message, hashlib.sha256).digest()).decode()
    return {
        "webhook-id": event_id,
        "webhook-timestamp": str(timestamp),
        "webhook-signature": "v1," + signature,
    }


class WebhookSender:
    def __init__(self, *, resolver=resolve_addresses, transport=None, now=time.time):
        self.resolver, self.transport, self.now = resolver, transport, now

    async def send(self, claim, secret, authorize):
        body = claim.payload.encode()
        if len(body) > 16_384:
            return HookOutcome(accepted=False, retryable=False, error_code="WEBHOOK_PAYLOAD_BOUND")
        try:
            async with asyncio.timeout(15):
                parts = endpoint_parts(claim.endpoint_url)
                addresses = public_addresses(await self.resolver(parts.hostname))
                pinned = httpx.URL(claim.endpoint_url).copy_with(host=addresses[0], port=443)
                # Validation and pinning precede the final current-authority check.
                await authorize()
                headers = {
                    **standard_headers(secret, claim.event_id, int(self.now()), body),
                    "Host": parts.hostname,
                    "Content-Type": "application/json",
                    "User-Agent": "CPDI-Webhook/1",
                    "Accept": "application/json",
                }
                async with httpx.AsyncClient(
                    verify=True,
                    trust_env=False,
                    follow_redirects=False,
                    timeout=httpx.Timeout(10, connect=5),
                    http2=False,
                    limits=httpx.Limits(max_connections=1, max_keepalive_connections=0),
                    transport=self.transport,
                ) as client:
                    async with client.stream(
                        "POST",
                        pinned,
                        content=body,
                        headers=headers,
                        extensions={"sni_hostname": parts.hostname},
                    ) as response:
                        digest = hashlib.sha256()
                        size = 0
                        async for chunk in response.aiter_raw():
                            size += len(chunk)
                            if size > 4096:
                                # A 2xx proves receiver HTTP acceptance even if its body is too big.
                                return HookOutcome(
                                    accepted=200 <= response.status_code < 300,
                                    retryable=False,
                                    http_status=response.status_code,
                                    error_code="WEBHOOK_RESPONSE_BOUND",
                                )
                            digest.update(chunk)
                        accepted = 200 <= response.status_code < 300
                        retryable = (
                            response.status_code in {408, 425, 429} or response.status_code >= 500
                        )
                        return HookOutcome(
                            accepted=accepted,
                            retryable=retryable,
                            http_status=response.status_code,
                            error_code=None if accepted else "WEBHOOK_HTTP_REJECTED",
                            response_sha256=digest.hexdigest(),
                        )
        except (Forbidden, NotFound, Unauthorized) as failure:
            code = failure.to_error_detail().code
            return HookOutcome(
                accepted=False,
                retryable=False,
                error_code="WEBHOOK_PAYLOAD_INVALID"
                if code == "WEBHOOK_PAYLOAD_INVALID"
                else "WEBHOOK_AUTHORITY_REVOKED",
            )
        except ValueError:
            return HookOutcome(
                accepted=False, retryable=False, error_code="WEBHOOK_ENDPOINT_REJECTED"
            )
        except (TimeoutError, OSError, httpx.HTTPError):
            return HookOutcome(
                accepted=False, retryable=True, error_code="WEBHOOK_TRANSPORT_UNKNOWN"
            )


class WebhookService:
    def __init__(self, application_state, endpoints, vault, *, sender=None):
        self.state, self.endpoints, self.vault = application_state, endpoints, vault
        self.sender = sender or WebhookSender()

    def configuration(self, tenant):
        return {
            "configured": True,
            "endpoints": [
                {"key": key, "host": endpoint_parts(url).hostname}
                for key, url in sorted(self.endpoints.get(tenant, {}).items())
            ],
        }

    def _url(self, tenant, key):
        url = self.endpoints.get(tenant, {}).get(key)
        if url is None:
            raise ContractViolation(
                "Endpoint is not approved for this organization.",
                code="WEBHOOK_ENDPOINT_NOT_APPROVED",
            )
        endpoint_parts(url)
        return url

    def create(self, body, context):
        url = self._url(context.tenant_id, body.endpoint_key)
        secret = "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()
        register_secret(secret)
        sealed = self.vault.encrypt(
            json.dumps(
                {"tenant_id": context.tenant_id, "endpoint_url": url, "secret": secret},
                separators=(",", ":"),
            ).encode()
        ).decode()
        with self.state.write(context) as session:
            saved = session.webhooks.create(body, url, sealed, context)
        return WebhookSecretOnce(subscription=saved, signing_secret=secret)

    def _transaction(self, context, method, *args):
        with self.state.write(context) as session:
            return getattr(session.webhooks, method)(*args, context)

    async def execute(self, ticket, context):
        claim = await run_in_threadpool(self._transaction, context, "claim", ticket)
        if not isinstance(claim, HookClaim):
            return claim
        try:
            if self._url(claim.tenant_id, claim.endpoint_key) != claim.endpoint_url:
                raise ValueError("WEBHOOK_ENDPOINT_CHANGED")
            value = json.loads(self.vault.decrypt(claim.sealed_secret.get_secret_value().encode()))
            if (value["tenant_id"], value["endpoint_url"]) != (claim.tenant_id, claim.endpoint_url):
                raise ValueError("WEBHOOK_SECRET_SCOPE")

            register_secret(value["secret"])

            async def authorize():
                return await run_in_threadpool(self._transaction, context, "authorize_claim", claim)

            outcome = await self.sender.send(claim, value["secret"], authorize)
        except (InvalidToken, ValueError, KeyError, ContractViolation):
            outcome = HookOutcome(
                accepted=False, retryable=False, error_code="WEBHOOK_CONFIGURATION_UNAVAILABLE"
            )
        return await run_in_threadpool(self._transaction, context, "complete", claim, outcome)


def load_webhook_service(application_state, environment=None):
    env = os.environ if environment is None else environment
    endpoints_file = env.get("CPDI_WEBHOOK_ENDPOINTS_FILE")
    key_file = env.get("CPDI_WEBHOOK_VAULT_KEY_FILE")
    if not endpoints_file and not key_file:
        return None
    if not endpoints_file or not key_file:
        raise ValueError("WEBHOOK_CONFIGURATION_INCOMPLETE")
    vault = Fernet(read_secret_file(key_file, production=True).get_secret_value().encode())
    path = Path(endpoints_file)
    if path.stat().st_size > 65_536 or stat.S_IMODE(path.stat().st_mode) & 0o022:
        raise ValueError("WEBHOOK_ALLOWLIST_FILE_INVALID")
    data = json.loads(path.read_bytes())
    if (
        set(data) != {"version", "tenants"}
        or data["version"] != 1
        or not isinstance(data["tenants"], dict)
        or len(data["tenants"]) > 100
    ):
        raise ValueError("WEBHOOK_ALLOWLIST_INVALID")
    for tenant, endpoints in data["tenants"].items():
        if (
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}", tenant)
            or not isinstance(endpoints, dict)
            or len(endpoints) > 100
        ):
            raise ValueError("WEBHOOK_ALLOWLIST_INVALID")
        for key, url in endpoints.items():
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key):
                raise ValueError("WEBHOOK_ALLOWLIST_INVALID")
            endpoint_parts(url)
    return WebhookService(application_state, data["tenants"], vault)
