"""Tests for auth, session, CSRF, principal, and authorization models."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from cpdi_contracts import (
    AuthorizationDecision,
    BrowserAuthSettings,
    CSRFToken,
    Principal,
    ResourceRef,
    Session,
)

NOW = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
LATER = datetime(2024, 6, 1, 12, 30, tzinfo=UTC)
ABSOLUTE = datetime(2024, 6, 2, 0, 0, tzinfo=UTC)


def _resource_ref(**overrides: object) -> ResourceRef:
    payload: dict[str, object] = {
        "resource_type": "metric",
        "resource_id": "pop_total",
        "tenant_id": "tenant-1",
    }
    payload.update(overrides)
    return ResourceRef.model_validate(payload)


def _principal(**overrides: object) -> Principal:
    payload: dict[str, object] = {
        "principal_id": "user-1",
        "principal_type": "user",
        "tenant_id": "tenant-1",
        "roles": ["analyst"],
        "permissions": ["metric:read"],
        "active": True,
        "authenticated_at": NOW,
    }
    payload.update(overrides)
    return Principal.model_validate(payload)


def _authorization_decision(**overrides: object) -> AuthorizationDecision:
    payload: dict[str, object] = {
        "allowed": True,
        "action": "read",
        "resource": _resource_ref(),
        "reason_code": "ALLOWED_BY_POLICY",
        "policy_version": "1.0",
    }
    payload.update(overrides)
    return AuthorizationDecision.model_validate(payload)


def _session(**overrides: object) -> Session:
    payload: dict[str, object] = {
        "session_id": "sess-1",
        "principal": _principal(),
        "created_at": NOW,
        "last_seen_at": LATER,
        "idle_expires_at": LATER,
        "absolute_expires_at": ABSOLUTE,
    }
    payload.update(overrides)
    return Session.model_validate(payload)


def _csrf_token(**overrides: object) -> CSRFToken:
    payload: dict[str, object] = {
        "csrf_token": "x" * 32,
        "expires_at": LATER,
    }
    payload.update(overrides)
    return CSRFToken.model_validate(payload)


def _browser_auth_settings(**overrides: object) -> BrowserAuthSettings:
    return BrowserAuthSettings.model_validate(overrides)


FACTORIES = [
    _resource_ref,
    _principal,
    _authorization_decision,
    _session,
    _csrf_token,
    _browser_auth_settings,
]


@pytest.mark.parametrize("factory", FACTORIES)
def test_auth_models_instantiate(factory: object) -> None:
    """Each auth-domain model accepts valid data."""
    assert factory() is not None  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_auth_models_reject_unknown_fields(factory: object) -> None:
    """Every auth model forbids unknown fields."""
    with pytest.raises(ValidationError):
        factory(unknown_field="nope")  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_auth_models_are_frozen(factory: object) -> None:
    """Every auth model is immutable."""
    model = factory()  # type: ignore[operator]
    field_name = next(iter(model.model_fields))
    with pytest.raises((ValidationError, TypeError)):
        setattr(model, field_name, getattr(model, field_name))


@pytest.mark.parametrize("factory", FACTORIES)
def test_auth_models_json_round_trip(factory: object) -> None:
    """Auth models serialize and deserialize without loss."""
    model = factory()  # type: ignore[operator]
    restored = type(model).model_validate_json(model.model_dump_json())
    assert restored == model


def test_principal_type_literal() -> None:
    """Principal enforces principal_type literal."""
    principal = _principal()
    assert principal.principal_type == "user"
    with pytest.raises(ValidationError):
        _principal(principal_type="bot")  # type: ignore[arg-type]


def test_authorization_decision_fields() -> None:
    """AuthorizationDecision stores allowed, action, and resource."""
    decision = _authorization_decision()
    assert decision.allowed is True
    assert decision.action == "read"
    assert decision.resource.resource_id == "pop_total"


def test_session_links_principal() -> None:
    """Session embeds a Principal."""
    session = _session()
    assert session.session_id == "sess-1"
    assert session.principal.principal_id == "user-1"
    assert session.absolute_expires_at == ABSOLUTE


def test_csrf_token_min_length() -> None:
    """CSRFToken enforces minimum token length."""
    token = _csrf_token()
    assert len(token.csrf_token) == 32
    with pytest.raises(ValidationError):
        _csrf_token(csrf_token="short")  # noqa: S106


def test_browser_auth_settings_fixed_contract() -> None:
    """BrowserAuthSettings fixes the production browser contract."""
    settings = _browser_auth_settings()
    assert settings.cookie_name == "__Host-cpdi_session"
    assert settings.session_idle_timeout_seconds == 1800
    assert settings.session_absolute_lifetime_seconds == 43200
    assert settings.cookie_secure is True
    assert settings.cookie_http_only is True
    assert settings.cookie_same_site == "strict"
    assert settings.csrf_header_name == "X-CSRF-Token"


def test_browser_auth_settings_rejects_override() -> None:
    """BrowserAuthSettings rejects overridden Literal defaults."""
    with pytest.raises(ValidationError):
        _browser_auth_settings(cookie_name="other_cookie")  # type: ignore[arg-type]
