"""Static acceptance for the constrained Oracle Always Free pilot."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_oracle_pilot_stays_within_memory_budget_and_single_run_concurrency() -> None:
    overlay = yaml.safe_load((ROOT / "ops/oracle/compose.pilot.yaml").read_text(encoding="utf-8"))
    services = overlay["services"]
    expected_mebibytes = {
        "api": 1536,
        "api-internal": 1536,
        "dagster-code": 3072,
        "dagster-web": 768,
        "dagster-daemon": 1536,
    }
    assert set(services) == set(expected_mebibytes)
    # Both API listeners are separate processes; omitting the internal service
    # understates the fixed host's consumption by 1.5 GiB.
    assert sum(expected_mebibytes.values()) == 8448
    assert sum(expected_mebibytes.values()) <= 9 * 1024

    for name, mebibytes in expected_mebibytes.items():
        memory = services[name]["deploy"]["resources"]["limits"]["memory"]
        expected = f"{mebibytes // 1024}G" if mebibytes % 1024 == 0 else f"{mebibytes}M"
        assert memory == expected
        assert services[name]["environment"]["DAGSTER_MAX_CONCURRENT_RUNS"] == "1"
        assert services[name]["environment"]["QUERY_MAX_THREADS"] == "1"


def test_oracle_pilot_keeps_state_disposable_and_ports_private_by_default() -> None:
    overlay_text = (ROOT / "ops/oracle/compose.pilot.yaml").read_text(encoding="utf-8")
    base_text = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    runbook = (ROOT / "ops/runbooks/ORACLE_ALWAYS_FREE.md").read_text(encoding="utf-8")

    assert 'CPDI_LITESTREAM_REQUIRED: "false"' in overlay_text
    assert 'CPDI_ENTITY_GOLD_READY: "false"' in overlay_text
    assert "127.0.0.1}:${CPDI_API_HOST_PORT:-8000}:8000" in base_text
    assert "127.0.0.1:3000:3000" in base_text
    assert "emulation is prohibited" in runbook
    assert "Port 443 stays closed until a domain and valid certificate" in runbook


def test_oracle_pilot_nginx_denies_internal_paths_and_has_bounded_logs() -> None:
    nginx = (ROOT / "ops/nginx/oracle-pilot-http.conf").read_text(encoding="utf-8")
    overlay = (ROOT / "ops/oracle/compose.pilot.yaml").read_text(encoding="utf-8")

    assert "limit_req_zone" in nginx
    assert "location ~ ^/(internal|admin|srv|state|cache|work)/" in nginx
    assert "proxy_pass http://127.0.0.1:8000" in nginx
    assert 'max-size: "10m"' in overlay
    assert 'max-file: "3"' in overlay
