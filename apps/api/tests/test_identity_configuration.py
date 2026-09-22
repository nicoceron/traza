"""OIDC deployment configuration must not weaken the existing external-secret policy."""

import pytest

from cpdi_api.identity_configuration import load_customer_identity

NAMES = (
    "CPDI_OIDC_ISSUER",
    "CPDI_OIDC_CLIENT_ID",
    "CPDI_OIDC_CLIENT_SECRET_FILE",
    "CPDI_OIDC_COOKIE_SECRET_FILE",
    "CPDI_CUSTOMER_PUBLIC_ORIGIN",
)


@pytest.fixture
def configuration(monkeypatch, tmp_path):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CPDI_ENVIRONMENT", "production")
    client, cookie = tmp_path / "client", tmp_path / "cookie"
    client.write_text("isolated-client-key-" * 3)
    cookie.write_text("isolated-cookie-key-" * 3)
    client.chmod(0o600)
    cookie.chmod(0o600)
    values = ("https://identity.test", "client-id", str(client), str(cookie), "https://web.test")
    return dict(zip(NAMES, values, strict=True)), client, cookie


def test_absent_disabled_partial_fails_and_complete_is_valid(configuration, monkeypatch):
    values, _, _ = configuration
    assert load_customer_identity() is None
    monkeypatch.setenv("CPDI_OIDC_CLIENT_ID", "client-id")
    with pytest.raises(ValueError, match="INCOMPLETE"):
        load_customer_identity()
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    config = load_customer_identity()
    assert config.callback_url == "https://web.test/v1/auth/callback"
    assert config.issuer == "https://identity.test"
    assert "isolated-client-key" not in repr(config)


def test_production_secret_permissions_placeholder_and_missing_file(configuration, monkeypatch):
    values, client, cookie = configuration
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    cookie.chmod(0o644)
    with pytest.raises(ValueError, match="PERMISSIONS"):
        load_customer_identity()
    cookie.chmod(0o600)
    client.write_text("default-secret-for-deployment")
    with pytest.raises(ValueError, match="SECRET_VALUE"):
        load_customer_identity()
    client.unlink()
    with pytest.raises(ValueError, match="UNREADABLE"):
        load_customer_identity()
