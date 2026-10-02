from __future__ import annotations

import json
from email.message import Message
from pathlib import Path

import pytest
from ops.runtime import load_acceptance
from ops.runtime.load_acceptance import (
    LoadAcceptanceError,
    load_plan,
    run_load_acceptance,
    write_evidence,
)


def _plan(tmp_path: Path, **updates) -> Path:
    document = {
        "schema_version": "1.0",
        "base_url": "https://api.cpdi.test",
        "concurrency": 2,
        "timeout_seconds": 2,
        "profile": {
            "release_id": "native-stack-r1-test",
            "region": "test-region",
            "instance_type": "test-instance",
            "cpu_count": 2,
            "memory_bytes": 4_294_967_296,
            "catalog_asset_count": 100,
            "materialized_dataset_count": 10,
            "data_volume_bytes": 1_000_000,
            "cache_state": "warm",
            "estimated_monthly_cost_usd": 20,
            "load_test_cost_usd": 0.01,
        },
        "scenarios": [
            {
                "scenario_id": "ready",
                "method": "GET",
                "auth": "none",
                "path": "/health/ready",
                "request_count": 3,
                "expected_statuses": [200],
                "max_p95_ms": 2000,
                "max_error_rate": 0,
            }
        ],
        **updates,
    }
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_plan_rejects_insecure_origins_and_secret_fields(tmp_path: Path) -> None:
    with pytest.raises(LoadAcceptanceError, match="LOAD_BASE_URL_INVALID"):
        load_plan(_plan(tmp_path, base_url="http://api.cpdi.test"))
    with pytest.raises(LoadAcceptanceError, match="LOAD_PLAN_SECRET_FIELD_FORBIDDEN"):
        load_plan(_plan(tmp_path, **{"api_token": "forbidden"}))
    profile = json.loads(_plan(tmp_path).read_text())["profile"]
    profile["api_key"] = "forbidden"
    with pytest.raises(LoadAcceptanceError, match="LOAD_PLAN_SECRET_FIELD_FORBIDDEN"):
        load_plan(_plan(tmp_path, profile=profile))


def test_lan_profile_is_explicit_read_only_and_cannot_claim_production(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(LoadAcceptanceError, match="LOAD_BASE_URL_INVALID"):
        load_plan(_plan(tmp_path, base_url="http://192.168.80.178"))
    path = _plan(tmp_path, environment="lan_pilot", base_url="http://192.168.80.178")
    document = json.loads(path.read_text())
    document["profile"]["estimated_monthly_cost_usd"] = None
    document["profile"]["load_test_cost_usd"] = None
    document["scenarios"][0]["path"] = "/api/cpdi-geo?view=layers"
    path.write_text(json.dumps(document))
    monkeypatch.setattr(
        load_acceptance,
        "_one_request",
        lambda **_kwargs: {
            "status": 200,
            "elapsed_ms": 10.0,
            "response_bytes": 64,
            "passed": True,
            "safe_error_code": None,
        },
    )
    report = run_load_acceptance(load_plan(path))
    assert report["status"] == "pass"
    assert report["environment"] == "lan_pilot"
    assert report["acceptance_scope"] == "bounded_lan_pilot_http"
    assert report["profile"]["load_test_cost_usd"] is None
    assert report["release_identity_verified"] is False
    token = tmp_path / "token"
    token.write_text("private-token")
    token.chmod(0o600)
    with pytest.raises(LoadAcceptanceError, match="LOAD_PILOT_READ_ONLY_ANONYMOUS"):
        run_load_acceptance(load_plan(path), token_file=token)
    document["scenarios"][0]["method"] = "POST"
    path.write_text(json.dumps(document))
    with pytest.raises(LoadAcceptanceError, match="LOAD_PILOT_READ_ONLY_ANONYMOUS"):
        load_plan(path)


@pytest.mark.parametrize(
    "origin",
    [
        "http://127.0.0.1",
        "http://169.254.169.254",
        "http://8.8.8.8",
        "http://localhost",
        "http://api.cpdi.test",
        "http://[::1]",
    ],
)
def test_lan_profile_rejects_non_lan_destinations(tmp_path: Path, origin: str) -> None:
    with pytest.raises(LoadAcceptanceError, match="LOAD_BASE_URL_INVALID"):
        load_plan(_plan(tmp_path, environment="lan_pilot", base_url=origin))


@pytest.mark.parametrize("view", ["tile", "manifest", "unknown", "layers&view=selection"])
def test_geo_load_only_accepts_analytical_json_reads(tmp_path: Path, view: str) -> None:
    document = json.loads(_plan(tmp_path).read_text())
    document["scenarios"][0]["path"] = f"/api/cpdi-geo?view={view}"
    with pytest.raises(LoadAcceptanceError, match="LOAD_GEO_VIEW_INVALID"):
        load_plan(_plan(tmp_path, scenarios=document["scenarios"]))


def test_plan_requires_complete_load_profile_and_safe_routes(tmp_path: Path) -> None:
    with pytest.raises(LoadAcceptanceError, match="LOAD_PROFILE_INVALID"):
        load_plan(_plan(tmp_path, profile={"cache_state": "warm"}))
    scenarios = [
        {
            "scenario_id": "escape",
            "method": "GET",
            "auth": "bearer",
            "path": "/v1/../admin",
            "request_count": 1,
            "expected_statuses": [200],
            "max_p95_ms": 100,
            "max_error_rate": 0,
        }
    ]
    with pytest.raises(LoadAcceptanceError, match="LOAD_SCENARIO_INVALID"):
        load_plan(_plan(tmp_path, scenarios=scenarios))


def test_plan_rejects_false_green_statuses_and_thresholds(tmp_path: Path) -> None:
    scenario = json.loads(_plan(tmp_path).read_text())["scenarios"][0]
    scenario["expected_statuses"] = [503]
    with pytest.raises(LoadAcceptanceError, match="LOAD_SCENARIO_INVALID"):
        load_plan(_plan(tmp_path, scenarios=[scenario]))
    scenario["expected_statuses"] = [200]
    scenario["max_error_rate"] = 1
    with pytest.raises(LoadAcceptanceError, match="LOAD_SCENARIO_INVALID"):
        load_plan(_plan(tmp_path, scenarios=[scenario]))
    scenario["max_error_rate"] = 0
    scenario["max_p95_ms"] = float("inf")
    with pytest.raises(LoadAcceptanceError, match="LOAD_SCENARIO_INVALID"):
        load_plan(_plan(tmp_path, scenarios=[scenario]))


def test_bearer_scenarios_require_private_token_file(tmp_path: Path) -> None:
    scenario = json.loads(_plan(tmp_path).read_text())["scenarios"][0]
    scenario.update(
        {
            "scenario_id": "catalog",
            "path": "/v1/catalog/assets?query=PIB&limit=20",
            "auth": "bearer",
        }
    )
    plan = load_plan(_plan(tmp_path, scenarios=[scenario]))
    with pytest.raises(LoadAcceptanceError, match="LOAD_BEARER_TOKEN_REQUIRED"):
        run_load_acceptance(plan)


def test_token_file_must_be_private(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text("fixture-token", encoding="utf-8")
    token.chmod(0o644)
    with pytest.raises(LoadAcceptanceError, match="LOAD_TOKEN_FILE_INVALID"):
        run_load_acceptance(load_plan(_plan(tmp_path)), token_file=token)


def test_receipt_is_bounded_and_contains_no_token_or_response_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = tmp_path / "token"
    token.write_text("fixture-secret-token", encoding="utf-8")
    token.chmod(0o600)

    def fake_request(**kwargs):
        assert kwargs["token"] == "fixture-secret-token"
        return {
            "status": 200,
            "elapsed_ms": 12.5,
            "response_bytes": 64,
            "passed": True,
            "safe_error_code": None,
        }

    monkeypatch.setattr(load_acceptance, "_one_request", fake_request)
    report = run_load_acceptance(load_plan(_plan(tmp_path)), token_file=token)
    encoded = json.dumps(report)
    assert report["status"] == "pass"
    assert report["raw_response_bodies_retained"] is False
    assert report["release_identity_verified"] is True
    assert report["scenarios"][0]["p95_ms"] == 12.5
    assert report["profile"]["catalog_asset_count"] == 100
    assert report["total_requests"] == 3
    assert "fixture-secret-token" not in encoded


def test_threshold_failure_is_explicit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        load_acceptance,
        "_one_request",
        lambda **_kwargs: {
            "status": 503,
            "elapsed_ms": 2500.0,
            "response_bytes": 0,
            "passed": False,
            "safe_error_code": "LOAD_STATUS_UNEXPECTED",
        },
    )
    report = run_load_acceptance(load_plan(_plan(tmp_path)))
    assert report["status"] == "fail"
    assert report["release_identity_verified"] is False
    assert report["scenarios"][0]["safe_error_counts"] == {"LOAD_STATUS_UNEXPECTED": 3}


def test_p95_threshold_is_strict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        load_acceptance,
        "_one_request",
        lambda **_kwargs: {
            "status": 200,
            "elapsed_ms": 2000.0,
            "response_bytes": 32,
            "passed": True,
            "safe_error_code": None,
        },
    )
    assert run_load_acceptance(load_plan(_plan(tmp_path)))["status"] == "fail"


def test_response_must_be_json_from_expected_release(monkeypatch: pytest.MonkeyPatch) -> None:
    class Response:
        status = 200

        def __init__(self, body: bytes, content_type: str = "application/json") -> None:
            self.body = body
            self.headers = Message()
            self.headers["Content-Type"] = content_type

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit: int) -> bytes:
            return self.body

    class Opener:
        def __init__(self, response: Response) -> None:
            self.response = response

        def open(self, *_args, **_kwargs):
            return self.response

    scenario = {
        "scenario_id": "ready",
        "method": "GET",
        "auth": "none",
        "path": "/health/ready",
        "expected_statuses": [200],
    }
    monkeypatch.setattr(
        load_acceptance.urllib.request,
        "build_opener",
        lambda *_args: Opener(Response(b'{"release_id":"wrong"}')),
    )
    result = load_acceptance._one_request(
        base_url="https://api.cpdi.test",
        scenario=scenario,
        timeout_seconds=1,
        token=None,
        sequence=0,
        expected_release_id="expected",
    )
    assert result["safe_error_code"] == "LOAD_RELEASE_MISMATCH"


def test_evidence_receipt_is_create_only(tmp_path: Path) -> None:
    receipt = tmp_path / "receipt.json"
    write_evidence(receipt, {"status": "pass"})
    assert json.loads(receipt.read_text()) == {"status": "pass"}
    with pytest.raises(LoadAcceptanceError, match="LOAD_EVIDENCE_PATH_INVALID"):
        write_evidence(receipt, {"status": "replaced"})
