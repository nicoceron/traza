"""P22 Nginx, systemd, tailnet, and recovery-policy tests."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


class _ComposeLoader(yaml.SafeLoader):
    pass


_ComposeLoader.add_constructor("!reset", lambda loader, node: None)


def test_direct_nginx_has_tls_limits_headers_and_streaming() -> None:
    config = (ROOT / "ops/nginx/direct.conf").read_text(encoding="utf-8")
    for required in (
        "listen 443 ssl",
        "client_max_body_size 10m",
        "Strict-Transport-Security",
        "X-Content-Type-Options nosniff",
        "frame-ancestors 'none'",
        'Cache-Control "no-store, private"',
        "proxy_buffering off",
        "proxy_read_timeout 300s",
        "proxy_set_header X-Forwarded-For $remote_addr",
    ):
        assert required in config
    assert "X-XSS-Protection" not in config
    assert "proxy_pass http://127.0.0.1:8000" in config
    assert "allow 100.64.0.0/10" in config


def test_cloudflare_mode_is_strict_authenticated_and_origin_restricted() -> None:
    config = (ROOT / "ops/nginx/cloudflare.conf").read_text(encoding="utf-8")
    assert "Full (strict)" in config
    assert "ssl_verify_client on" in config
    assert "if ($cloudflare_proxy = 0) { return 403; }" in config
    assert "real_ip_header CF-Connecting-IP" in config
    assert "Flexible" not in config
    assert "proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for" not in config


def test_nginx_never_serves_internal_state_paths() -> None:
    for name in ("direct.conf", "cloudflare.conf"):
        config = (ROOT / "ops/nginx" / name).read_text(encoding="utf-8")
        assert "location ~ ^/(internal|admin|srv|state|cache|work)/ { return 404; }" in config
        assert "root /srv/cpdi" not in config
        assert "alias /srv/cpdi" not in config


def test_systemd_unit_is_bounded_oneshot_compose_controller() -> None:
    unit = (ROOT / "ops/systemd/cpdi-compose.service").read_text(encoding="utf-8")
    for required in (
        "After=network-online.target tailscaled.service docker.service",
        "Requires=docker.service",
        "Type=oneshot",
        "RemainAfterExit=yes",
        "config --quiet",
        "up --detach --remove-orphans --wait",
        "--no-build --pull always",
        "ops/runtime/image_preflight.py",
        "down --timeout 30",
        "Restart=on-failure",
        "--file /opt/cpdi/compose.production.yaml",
    ):
        assert required in unit
    assert "/bin/sh" not in unit


def test_firewall_forbids_public_admin_and_origin_ports() -> None:
    rules = (ROOT / "ops/firewall/ufw.rules").read_text(encoding="utf-8")
    assert "allow 80/tcp" in rules and "allow 443/tcp" in rules
    for port in (22, 3000, 4000, 8000):
        assert f"deny {port}/tcp" in rules


def test_tailnet_policy_is_narrow_and_ssh_requires_check() -> None:
    policy = (ROOT / "ops/tailscale/grants.example.hujson").read_text(encoding="utf-8")
    assert '"tag:cpdi-server"' in policy
    assert '"group:cpdi-admins"' in policy
    assert '"action": "check"' in policy
    assert '"src": ["*"]' not in policy


def test_litestream_is_pinned_in_production_and_risk_is_explicit() -> None:
    config = yaml.safe_load((ROOT / "ops/litestream/litestream.yml").read_text(encoding="utf-8"))
    risk = (ROOT / "ops/runbooks/STATE_RECOVERY_RISK.md").read_text(encoding="utf-8")
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    overlay = (ROOT / "compose.production.yaml").read_text(encoding="utf-8")
    assert len(config["dbs"]) == 4
    assert config["dbs"][-1]["recursive"] is True
    assert config["dbs"][-1]["pattern"] == "*.db"
    assert 'CPDI_LITESTREAM_REQUIRED: "true"' in overlay
    assert "${CPDI_LITESTREAM_IMAGE:?CPDI_LITESTREAM_IMAGE is required}" in overlay
    assert "configured but" in risk
    assert "litestream:" not in compose
    assert "LITESTREAM_ENABLED=true" in (ROOT / "ops/env/production.env").read_text(
        encoding="utf-8"
    )
    overlay_data = yaml.load(overlay, Loader=_ComposeLoader)  # noqa: S506 - SafeLoader subclass
    api_environment = overlay_data["services"]["api"]["environment"]
    assert api_environment["CPDI_RUN_PRODUCTION_PREFLIGHT"] == "true"
    assert api_environment["CPDI_LITESTREAM_REQUIRED"] == "true"
    assert api_environment["CPDI_LITESTREAM_CONFIG_PATH"] == "/etc/cpdi/litestream/litestream.yml"
    assert "CPDI_RECOVERY_REPLICA_URI" in api_environment


def test_required_runbooks_cover_operations_and_no_crash_recovery_claim() -> None:
    runbooks = "\n".join(
        path.read_text(encoding="utf-8") for path in sorted((ROOT / "ops/runbooks").glob("*.md"))
    )
    for topic in (
        "bootstrap",
        "deploy",
        "rollback",
        "reboot",
        "disk pressure",
        "certificate",
        "secret",
        "Cloudflare",
        "Full (strict)",
        "LITESTREAM_ENABLED=true",
        "CPDI_LITESTREAM_REQUIRED=true",
        "isolated restore",
    ):
        assert topic.casefold() in runbooks.casefold()
    assert "does not guarantee automatic child-worker recovery" in runbooks
