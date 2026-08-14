"""Authentication, session, CSRF, principal, and authorization models.

All models use Pydantic v2 with ``extra="forbid"`` and ``frozen=True``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# Resource reference
# ---------------------------------------------------------------------------


class ResourceRef(BaseModel):
    """A reference to a protected resource."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    resource_type: str
    resource_id: str
    tenant_id: str | None = None


# ---------------------------------------------------------------------------
# Principal
# ---------------------------------------------------------------------------


class Principal(BaseModel):
    """An authenticated principal (user, API client, or internal service)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    principal_id: str
    principal_type: Literal["user", "api_client", "internal_service"]
    tenant_id: str | None
    roles: list[str]
    permissions: list[str]
    active: bool
    authenticated_at: datetime


# ---------------------------------------------------------------------------
# Authorization decision
# ---------------------------------------------------------------------------


class AuthorizationDecision(BaseModel):
    """An authorization decision for a resource and action."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    allowed: bool
    action: str
    resource: ResourceRef
    reason_code: str
    policy_version: str


# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------


class Session(BaseModel):
    """A browser session view.

    Corresponds to ``BrowserSessionView`` in the spec.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str
    principal: Principal
    created_at: datetime
    last_seen_at: datetime
    idle_expires_at: datetime
    absolute_expires_at: datetime


# ---------------------------------------------------------------------------
# CSRF token
# ---------------------------------------------------------------------------


class CSRFToken(BaseModel):
    """A CSRF token response with an expiry.

    Corresponds to ``CsrfTokenResponse`` in the spec.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    csrf_token: str = Field(min_length=32, max_length=512)
    expires_at: datetime


# ---------------------------------------------------------------------------
# Browser auth settings
# ---------------------------------------------------------------------------


class BrowserAuthSettings(BaseModel):
    """Frozen browser authentication settings.

    Fixes the production browser contract: ``__Host-cpdi_session`` cookie,
    Secure, HttpOnly, SameSite=Strict, Path=/, no Domain, 1800-second idle
    timeout, 43200-second absolute timeout, 300-second touch interval, and
    32-byte session/CSRF entropy.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    cookie_name: Literal["__Host-cpdi_session"] = "__Host-cpdi_session"
    session_idle_timeout_seconds: Literal[1800] = 1800
    session_absolute_lifetime_seconds: Literal[43200] = 43200
    session_touch_interval_seconds: Literal[300] = 300
    session_token_bytes: Literal[32] = 32
    csrf_token_bytes: Literal[32] = 32
    cookie_secure: Literal[True] = True
    cookie_http_only: Literal[True] = True
    cookie_same_site: Literal["strict"] = "strict"
    cookie_path: Literal["/"] = "/"
    csrf_header_name: Literal["X-CSRF-Token"] = "X-CSRF-Token"
    password_min_length: int = Field(default=14, ge=12, le=256)
    argon2_memory_cost_kib: int = Field(default=65536, ge=19456, le=262144)
    argon2_time_cost: int = Field(default=3, ge=2, le=10)
    argon2_parallelism: int = Field(default=1, ge=1, le=4)
