"""Actual Authlib code exchange and signature verification against an isolated provider fixture."""

import base64
import hashlib
import time
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import httpx2 as httpx
import pytest
from authlib.integrations.starlette_client import OAuth
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import RSAKey

from cpdi_api import create_app
from cpdi_api.identity_routes import SESSION_COOKIE, OIDCConfiguration
from cpdi_contracts import MutationContext
from cpdi_contracts.identity import InviteMember

ORIGIN = "https://api.example.test"
ISSUER = "https://identity.example.test"


@pytest.fixture
def identity_app(api_bundle, monkeypatch):
    key = RSAKey.generate_key(2048, parameters={"kid": "isolated-key"})
    flow = {"override": {}, "metadata_override": {}, "token_requests": 0}

    def provider(request):
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": ISSUER + "/authorize",
                    "token_endpoint": ISSUER + "/token",
                    "jwks_uri": ISSUER + "/keys",
                    "response_types_supported": ["code"],
                    "subject_types_supported": ["public"],
                    "id_token_signing_alg_values_supported": ["RS256"],
                    "code_challenge_methods_supported": ["S256"],
                    **flow["metadata_override"],
                },
            )
        if request.url.path == "/keys":
            return httpx.Response(200, json={"keys": [key.as_dict(private=False)]})
        if request.url.path == "/token":
            flow["token_requests"] += 1
            posted = parse_qs(request.content.decode())
            verifier = posted["code_verifier"][0]
            challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
                .decode()
                .rstrip("=")
            )
            assert challenge == flow["challenge"]
            assert posted["redirect_uri"] == [ORIGIN + "/v1/auth/callback"]
            payload = {
                "iss": ISSUER,
                "sub": "isolated-person",
                "aud": "isolated-client",
                "iat": int(time.time()),
                "exp": int(time.time()) + 300,
                "nonce": flow["nonce"],
                "email": "person@example.test",
                "email_verified": True,
                **flow["override"],
            }
            signing_key = RSAKey.generate_key(2048) if flow.get("wrong_signature") else key
            encoded = jwt.encode({"alg": "RS256", "kid": "isolated-key"}, payload, signing_key)
            return httpx.Response(
                200,
                json={
                    "access_token": "isolated-provider-token",
                    "token_type": "Bearer",
                    "id_token": encoded,
                },
            )
        raise AssertionError(f"Unexpected test provider endpoint: {request.url.path}")

    register = OAuth.register

    def with_transport(self, *args, **kwargs):
        kwargs["client_kwargs"]["transport"] = httpx.MockTransport(provider)
        return register(self, *args, **kwargs)

    monkeypatch.setattr(OAuth, "register", with_transport)
    config = OIDCConfiguration(
        issuer=ISSUER,
        client_id="isolated-client",
        client_secret="isolated-client-secret",  # noqa: S106 - isolated provider fixture
        cookie_secret="isolated-signing-key-" * 3,
        public_origin=ORIGIN,
        callback_url=ORIGIN + "/v1/auth/callback",
    )
    app = create_app(
        api_bundle.settings.model_copy(update={"cors_allowed_origins": [ORIGIN]}),
        replace(api_bundle.services, customer_identity=config),
    )
    context = MutationContext(
        trace_id="test-invite",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="test",
        idempotency_key="test-invite-1",
    )
    with api_bundle.state.write(context) as session:
        invitation = session.identity.invite(
            InviteMember(email="person@example.test", role="workspace_admin"), context
        )
    return TestClient(app, base_url=ORIGIN), invitation, flow, api_bundle


def start_login(client, invitation, flow):
    response = client.post(
        "/v1/auth/login",
        headers={"Origin": ORIGIN},
        json={"invite_token": invitation.token.get_secret_value()},
    )
    assert response.status_code == 200, response.text
    query = parse_qs(urlsplit(response.json()["authorization_url"]).query)
    assert query["code_challenge_method"] == ["S256"]
    flow["challenge"] = query["code_challenge"][0]
    flow["nonce"] = query["nonce"][0]
    return query["state"][0]


def test_oidc_login_real_signature_session_csrf_membership_and_logout(identity_app):
    client, invitation, flow, bundle = identity_app
    state = start_login(client, invitation, flow)
    callback = client.get(
        "/v1/auth/callback",
        params={"code": "isolated-code", "state": state},
        follow_redirects=False,
    )
    assert callback.status_code == 303 and callback.headers["location"] == ORIGIN + "/cases"
    cookies = callback.headers.get_list("set-cookie")
    assert any(
        SESSION_COOKIE in cookie
        and "HttpOnly" in cookie
        and "Secure" in cookie
        and "SameSite=lax" in cookie
        for cookie in cookies
    )
    response = client.get("/v1/auth/session")
    assert response.status_code == 200, response.text
    session = response.json()
    assert session["principal"]["tenant_id"] == "tenant-a"
    assert session["principal"]["roles"] == ["workspace_admin"]
    assert "*" not in session["principal"]["permissions"]
    assert client.get("/v1/me").status_code == 200
    endpoint = "/v1/identity/invites"
    payload = {"email": "second@example.test", "role": "viewer"}
    headers = {"Origin": ORIGIN, "Idempotency-Key": "second-invite"}
    assert client.post(endpoint, json=payload, headers=headers).status_code == 403
    headers["X-CSRF-Token"] = session["csrf_token"]
    assert (
        client.post(
            endpoint, json=payload, headers={**headers, "Origin": "https://evil.example.test"}
        ).status_code
        == 403
    )
    created = client.post(endpoint, json=payload, headers=headers)
    assert created.status_code == 201, created.text
    assert created.json()["invite"]["tenant_id"] == "tenant-a"
    page = client.get("/v1/identity/invites", params={"limit": 1, "offset": 1})
    assert page.status_code == 200 and len(page.json()) == 1
    assert page.json()[0]["invite_id"] == invitation.invite.invite_id
    assert client.get("/v1/identity/invites", params={"limit": 101}).status_code == 422
    assert client.get("/v1/identity/members").headers["cache-control"] == "no-store, private"
    assert client.post("/v1/auth/logout", json={}, headers=headers).status_code == 200
    assert client.get("/v1/me").status_code == 401
    assert client.post("/v1/auth/logout", json={}, headers=headers).status_code == 200
    # No provider or application secrets are allowed in the structured request logs.
    logs = str(bundle.logger.events)
    assert "isolated-provider-token" not in logs
    assert invitation.token.get_secret_value() not in logs
    assert created.json()["token"] not in logs


def test_signature_failure_and_consumed_browser_flow(identity_app):
    client, invitation, flow, _ = identity_app
    state = start_login(client, invitation, flow)
    flow["wrong_signature"] = True
    response = client.get(
        "/v1/auth/callback",
        params={"code": "isolated-code", "state": state},
        follow_redirects=False,
    )
    assert response.headers["location"].endswith("?login=failed")
    assert not client.cookies.get(SESSION_COOKIE)
    flow["wrong_signature"] = False
    state = start_login(client, invitation, flow)
    assert (
        client.get(
            "/v1/auth/callback",
            params={"code": "isolated-code", "state": state},
            follow_redirects=False,
        ).headers["location"]
        == ORIGIN + "/cases"
    )
    replay = client.get(
        "/v1/auth/callback",
        params={"code": "isolated-code", "state": state},
        follow_redirects=False,
    )
    assert replay.headers["location"].endswith("?login=failed")


@pytest.mark.parametrize(
    "override",
    [
        {"nonce": "wrong-nonce"},
        {"aud": "another-client"},
        {"iss": "https://other.example.test"},
        {"exp": 1},
        {"email_verified": False},
        {"email": "wrong@example.test"},
    ],
)
def test_invalid_oidc_claims_do_not_create_a_session(identity_app, override):
    client, invitation, flow, _ = identity_app
    state = start_login(client, invitation, flow)
    flow["override"] = override
    response = client.get(
        "/v1/auth/callback",
        params={"code": "isolated-code", "state": state},
        follow_redirects=False,
    )
    assert response.headers["location"].endswith("?login=failed")
    assert not client.cookies.get(SESSION_COOKIE)
    assert client.get("/v1/auth/session").status_code == 401


def test_state_csrf_disabled_and_cookie_replay(identity_app, api_bundle):
    client, invitation, flow, _ = identity_app
    assert client.post("/v1/auth/login", json={}).status_code == 403
    state = start_login(client, invitation, flow)
    response = client.get(
        "/v1/auth/callback",
        params={"code": "isolated-code", "state": state + "tampered"},
        follow_redirects=False,
    )
    assert response.headers["location"].endswith("?login=failed")
    assert not client.cookies.get(SESSION_COOKIE)
    disabled = TestClient(api_bundle.public, base_url=ORIGIN)
    assert disabled.get("/v1/auth/config").json() == {"enabled": False}
    assert (
        disabled.post(
            "/v1/auth/login", json={}, headers={"Origin": "https://app.example.test"}
        ).status_code
        == 503
    )


def test_configuration_requires_https_fixed_callback_and_signing_secret():
    config = dict(
        issuer=ISSUER,
        client_id="id",
        client_secret="secret",  # noqa: S106 - configuration validation fixture
        cookie_secret="k" * 32,
        public_origin=ORIGIN,
        callback_url=ORIGIN + "/v1/auth/callback",
    )
    for change in (
        {"issuer": "http://identity.example.test"},
        {"cookie_secret": "short"},
        {"callback_url": "https://evil.example.test/callback"},
        {"callback_url": ORIGIN + "/unregistered-callback"},
    ):
        with pytest.raises(ValueError):
            OIDCConfiguration(**(config | change))


@pytest.mark.parametrize("endpoint", ["authorization_endpoint", "token_endpoint", "jwks_uri"])
@pytest.mark.parametrize(
    "target",
    [
        None,
        "http://identity.example.test/endpoint",
        "https://user:password@identity.example.test/endpoint",
        "https://identity.example.test/endpoint#fragment",
        "https://identity.example.test:invalid/endpoint",
        "https://identity.example.test/endpoint\n",
    ],
)
def test_unsafe_provider_endpoints_fail_before_code_exchange(identity_app, endpoint, target):
    client, invitation, flow, _ = identity_app
    flow["metadata_override"][endpoint] = target
    response = client.post(
        "/v1/auth/login",
        headers={"Origin": ORIGIN},
        json={"invite_token": invitation.token.get_secret_value()},
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "OIDC_ENDPOINT_INVALID"
    assert flow["token_requests"] == 0
    assert not client.cookies.get(SESSION_COOKIE)
    assert not client.cookies.get("__Host-cpdi-oauth")


@pytest.mark.parametrize("invitation", ["x" * 39, "x" * 129, "?" * 43])
def test_unbounded_or_invalid_invitation_cannot_create_oauth_state(identity_app, invitation):
    client, _, flow, _ = identity_app
    response = client.post(
        "/v1/auth/login", headers={"Origin": ORIGIN}, json={"invite_token": invitation}
    )
    assert response.status_code == 422
    assert flow["token_requests"] == 0
    assert not client.cookies.get("__Host-cpdi-oauth")
