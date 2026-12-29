"""Authlib OIDC integration and tenant-scoped account administration.

Protocol implementation follows Authlib's Starlette client integration:
https://docs.authlib.org/en/stable/oauth2/client/web/starlette.html
The provider authenticates; only P05 membership records authorize access.
"""

from __future__ import annotations

# FastAPI dependencies are constructed once when the routes are registered.
# ruff: noqa: B008
import hmac
import secrets
from urllib.parse import urlsplit

from fastapi import Depends, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from cpdi_api.security import require_idempotency
from cpdi_contracts import (
    DependencyUnavailable,
    Forbidden,
    MutationContext,
    Principal,
    ReadContext,
    Unauthorized,
)
from cpdi_contracts.identity import (
    InviteMember,
    InviteRecord,
    MemberRecord,
    OnboardOrganization,
    StartLogin,
    UpdateMember,
    VerifiedIdentity,
)

SESSION_COOKIE = "__Host-cpdi-session"
OAUTH_COOKIE = "__Host-cpdi-oauth"


class OIDCConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issuer: str
    client_id: str = Field(min_length=1)
    client_secret: SecretStr
    cookie_secret: SecretStr
    public_origin: str
    callback_url: str
    session_lifetime_seconds: int = Field(default=28_800, ge=300, le=28_800)

    @model_validator(mode="after")
    def safe_configuration(self):
        origin = urlsplit(self.public_origin)
        issuer = urlsplit(self.issuer)
        callback = urlsplit(self.callback_url)
        for value in (origin, issuer, callback):
            if value.scheme != "https" or not value.netloc or value.username or value.password:
                raise ValueError("OIDC_HTTPS_REQUIRED")
            if value.fragment or value.query:
                raise ValueError("OIDC_URL_INVALID")
        if origin.path or self.public_origin.endswith("/"):
            raise ValueError("OIDC_ORIGIN_INVALID")
        if (callback.scheme, callback.netloc) != (origin.scheme, origin.netloc):
            raise ValueError("OIDC_CALLBACK_ORIGIN_INVALID")
        if callback.path != "/v1/auth/callback":
            raise ValueError("OIDC_CALLBACK_PATH_INVALID")
        if len(self.cookie_secret.get_secret_value()) < 32:
            raise ValueError("OIDC_COOKIE_SECRET_TOO_SHORT")
        return self


def require_same_origin(request: Request, configuration: OIDCConfiguration) -> None:
    if request.headers.get("origin") != configuration.public_origin:
        raise Forbidden("A same-origin request is required.", code="SESSION_ORIGIN_DENIED")
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise Forbidden("Cross-site writes are not allowed.", code="SESSION_ORIGIN_DENIED")


def validate_provider_metadata(metadata: dict, configuration: OIDCConfiguration) -> None:
    """Enforce OIDC Discovery's TLS boundary before using discovered endpoints."""
    if metadata.get("issuer") != configuration.issuer:
        raise DependencyUnavailable(
            "Provider issuer does not match configuration.", code="OIDC_ISSUER_INVALID"
        )
    for name in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        value = metadata.get(name)
        try:
            endpoint = urlsplit(value) if isinstance(value, str) else None
            valid = (
                endpoint is not None
                and endpoint.scheme == "https"
                and endpoint.hostname
                and not endpoint.username
                and not endpoint.password
                and not endpoint.fragment
                and not any(character.isspace() for character in value)
            )
            if valid:
                # Accessing port also rejects a malformed/non-numeric port.
                _ = endpoint.port
        except ValueError:
            valid = False
        if not valid:
            raise DependencyUnavailable(
                "Provider endpoints must use valid HTTPS URLs.", code="OIDC_ENDPOINT_INVALID"
            )


def resolve_customer_session(request: Request, application_state) -> Principal:
    configuration = getattr(request.app.state, "oidc_configuration", None)
    if configuration is None:
        raise Unauthorized("Customer login is not configured.", code="CUSTOMER_LOGIN_DISABLED")
    token = request.cookies.get(SESSION_COOKIE, "")
    context = ReadContext(trace_id=request.state.trace_id)
    with application_state.read(context) as session:
        customer = session.identity.resolve_session(token)
        principal = session.principals.get_principal(customer.principal_id)
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        require_same_origin(request, configuration)
        csrf = request.headers.get("x-csrf-token", "")
        if not hmac.compare_digest(csrf.encode(), customer.csrf_token.get_secret_value().encode()):
            raise Forbidden("The session request token is invalid.", code="SESSION_CSRF_INVALID")
    return principal


def _private_response(payload, status_code=200):
    return JSONResponse(
        payload,
        status_code=status_code,
        headers={
            "Cache-Control": "no-store, private",
            "Pragma": "no-cache",
            "Referrer-Policy": "no-referrer",
        },
    )


def register_identity_routes(app, services, security, configuration: OIDCConfiguration | None):
    """Register even when disabled, so deployment state is visible without a fake login."""
    app.state.oidc_configuration = configuration
    provider = None
    if configuration is not None:
        from authlib.integrations.starlette_client import OAuth
        from starlette.middleware.sessions import SessionMiddleware

        app.add_middleware(
            SessionMiddleware,
            secret_key=configuration.cookie_secret.get_secret_value(),
            session_cookie=OAUTH_COOKIE,
            max_age=600,
            same_site="lax",
            https_only=True,
        )
        oauth = OAuth()
        provider = oauth.register(
            "workspace",
            client_id=configuration.client_id,
            client_secret=configuration.client_secret.get_secret_value(),
            server_metadata_url=configuration.issuer.rstrip("/")
            + "/.well-known/openid-configuration",
            client_kwargs={"scope": "openid email", "code_challenge_method": "S256", "timeout": 15},
        )
    manager = security.require("membership:manage", resource_type="workspace")
    onboarder = security.require("organization:create", resource_type="workspace")

    @app.get("/v1/auth/config", operation_id="identity.configuration")
    def auth_configuration():
        return _private_response({"enabled": configuration is not None})

    @app.post("/v1/auth/login", operation_id="identity.login")
    async def login(request: Request, body: StartLogin):
        if configuration is None or provider is None:
            raise DependencyUnavailable(
                "Customer login is not configured.", code="CUSTOMER_LOGIN_DISABLED"
            )
        require_same_origin(request, configuration)
        if body.signup and (body.invite_token or body.tenant_id or not request.app.state.commerce):
            raise Forbidden("Subscription registration unavailable.", code="SIGNUP_UNAVAILABLE")
        # A fresh browser flow prevents an attacker-supplied session being adopted.
        request.session.clear()
        metadata = await provider.load_server_metadata()
        validate_provider_metadata(metadata, configuration)
        request.session["cpdi_login"] = {
            "signup": body.signup,
            "tenant_id": body.tenant_id,
            "invite_token": body.invite_token.get_secret_value() if body.invite_token else None,
        }
        nonce = secrets.token_urlsafe(32)
        request.session["cpdi_nonce"] = nonce
        response = await provider.authorize_redirect(
            request,
            configuration.callback_url,
            nonce=nonce,
            code_verifier=secrets.token_urlsafe(48),
            prompt="select_account",
        )
        return _private_response({"authorization_url": response.headers["location"]})

    @app.get("/v1/auth/callback", operation_id="identity.callback")
    async def callback(request: Request):
        if configuration is None or provider is None:
            raise DependencyUnavailable(
                "Customer login is not configured.", code="CUSTOMER_LOGIN_DISABLED"
            )
        try:
            flow = request.session.get("cpdi_login")
            if not isinstance(flow, dict):
                raise Unauthorized("Login expired. Start again.", code="OIDC_FLOW_INVALID")
            validate_provider_metadata(await provider.load_server_metadata(), configuration)
            # Authlib verifies state, issuer, audience, time, signature, nonce and
            # PKCE during authorization-code exchange. Raw claims are never decoded here.
            token = await provider.authorize_access_token(
                request,
                claims_options={"iss": {"essential": True, "value": configuration.issuer}},
                leeway=60,
            )
            userinfo = token.get("userinfo")
            if (
                not userinfo
                or userinfo.get("iss") != configuration.issuer
                or userinfo.get("email_verified") is not True
                or not isinstance(userinfo.get("nonce"), str)
                or not hmac.compare_digest(userinfo["nonce"], request.session.get("cpdi_nonce", ""))
            ):
                raise Unauthorized(
                    "Provider identity could not be verified.", code="OIDC_IDENTITY_INVALID"
                )
            claims = VerifiedIdentity.model_validate(
                {
                    "issuer": userinfo["iss"],
                    "subject": userinfo["sub"],
                    "email": userinfo.get("email"),
                    "email_verified": userinfo.get("email_verified"),
                }
            )
            with services.application_state.read(
                ReadContext(trace_id=request.state.trace_id)
            ) as session:
                signup = flow.pop("signup", False)
                if signup and not request.app.state.commerce:
                    raise Forbidden("Subscription registration unavailable.")
                if signup:
                    target = session.identity.signup_target(claims)
                    flow["tenant_id"] = target.tenant_id
                else:
                    target = session.identity.login_target(claims, **flow)
            context = MutationContext(
                trace_id=request.state.trace_id,
                principal_id=target.principal_id,
                tenant_id=target.tenant_id,
                purpose_code="customer_signup" if signup else "customer_authentication",
                idempotency_key="oidc-" + secrets.token_urlsafe(24),
            )
            with services.application_state.write(context) as session:
                if signup and session.identity.billing(context) is None:
                    session.identity.create_workspace(claims, context)
                created = session.identity.complete_login(
                    claims,
                    context,
                    **flow,
                    lifetime_seconds=configuration.session_lifetime_seconds,
                )
        except Exception:
            # Do not put provider errors, tokens, claims or invitation secrets into
            # redirects, logs or a browser error response. Only clear a present
            # OAuth session so unauthenticated hits do not sign a new empty cookie.
            if request.session:
                request.session.clear()
            return RedirectResponse(
                configuration.public_origin + "/cases?login=failed",
                status_code=303,
                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
            )
        request.session.clear()
        response = RedirectResponse(
            configuration.public_origin + ("/suscripcion" if signup else "/cases"),
            status_code=303,
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )
        response.set_cookie(
            SESSION_COOKIE,
            created.token.get_secret_value(),
            max_age=configuration.session_lifetime_seconds,
            secure=True,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return response

    @app.get("/v1/auth/session", operation_id="identity.session")
    def current_session(request: Request):
        principal = resolve_customer_session(request, services.application_state)
        with services.application_state.read(security.read_context(request, principal)) as session:
            record = session.identity.resolve_session(request.cookies.get(SESSION_COOKIE, ""))
        return _private_response(
            {
                "principal": principal.model_dump(mode="json"),
                "csrf_token": record.csrf_token.get_secret_value(),
                "expires_at": record.expires_at.isoformat(),
            }
        )

    @app.post("/v1/auth/logout", operation_id="identity.logout")
    def logout(request: Request):
        if configuration is None:
            raise DependencyUnavailable(
                "Customer login is not configured.", code="CUSTOMER_LOGIN_DISABLED"
            )
        require_same_origin(request, configuration)
        try:
            principal = resolve_customer_session(request, services.application_state)
        except Unauthorized:
            # Expired/revoked sessions already have no authority. A repeat logout
            # should clear the obsolete cookie without trapping the UI in-session.
            principal = None
        if principal is not None:
            context = security.mutation_context(
                request, principal, "logout-" + secrets.token_urlsafe(24)
            )
            with services.application_state.write(context) as session:
                session.identity.logout(request.cookies.get(SESSION_COOKIE, ""), context)
        response = _private_response({"signed_out": True})
        if principal is not None:
            response.headers["X-Traza-State-Mutated"] = "1"
        response.delete_cookie(SESSION_COOKIE, secure=True, httponly=True, samesite="lax", path="/")
        return response

    @app.get(
        "/v1/identity/invites", response_model=list[InviteRecord], operation_id="identity.invites"
    )
    def invites(
        request: Request,
        principal: Principal = Depends(manager),
        limit: int = Query(50, ge=1, le=100),
        offset: int = Query(0, ge=0),
    ):
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            records = session.identity.invites(context, limit, offset)
        return _private_response([record.model_dump(mode="json") for record in records])

    def secret_response(created):
        return _private_response(
            {
                "invite": created.invite.model_dump(mode="json"),
                "token": created.token.get_secret_value(),
            },
            201,
        )

    @app.post("/v1/identity/invites", operation_id="identity.invite")
    def invite(
        request: Request,
        body: InviteMember,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        context = security.mutation_context(request, principal, key)
        with services.application_state.write(context) as session:
            return secret_response(session.identity.invite(body, context))

    @app.post(
        "/v1/identity/invites/{invite_id}/revoke",
        response_model=InviteRecord,
        operation_id="identity.invite_revoke",
    )
    def revoke_invite(
        invite_id: str,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        context = security.mutation_context(request, principal, key)
        with services.application_state.write(context) as session:
            record = session.identity.revoke_invite(invite_id, context)
        return _private_response(record.model_dump(mode="json"))

    @app.get(
        "/v1/identity/members", response_model=list[MemberRecord], operation_id="identity.members"
    )
    def members(
        request: Request,
        principal: Principal = Depends(manager),
        limit: int = Query(50, ge=1, le=100),
        offset: int = Query(0, ge=0),
    ):
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            records = session.identity.members(context, limit, offset)
        return _private_response([record.model_dump(mode="json") for record in records])

    @app.post(
        "/v1/identity/members/{principal_id}",
        response_model=MemberRecord,
        operation_id="identity.member_update",
    )
    def update_member(
        principal_id: str,
        request: Request,
        body: UpdateMember,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        context = security.mutation_context(request, principal, key)
        with services.application_state.write(context) as session:
            record = session.identity.update_member(principal_id, body, context)
        return _private_response(record.model_dump(mode="json"))

    @app.post("/v1/identity/organizations", operation_id="identity.organization")
    def organization(
        request: Request,
        body: OnboardOrganization,
        principal: Principal = Depends(onboarder),
        key: str = Depends(require_idempotency),
    ):
        context = security.mutation_context(request, principal, key)
        with services.application_state.write(context) as session:
            return secret_response(session.identity.onboard(body, context))
