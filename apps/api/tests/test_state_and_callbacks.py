from __future__ import annotations

import json

from fastapi.testclient import TestClient

from cpdi_api import CallbackSigner


def _create_report(api_bundle, key: str = "report-request-1"):
    with TestClient(api_bundle.public) as client:
        return client.post(
            "/v1/reports",
            json={"template_code": "decision_brief", "template_version": 1},
            headers={**api_bundle.auth, "Idempotency-Key": key},
        )


def test_case_create_and_replay_are_idempotent(api_bundle) -> None:
    headers = {**api_bundle.auth, "Idempotency-Key": "case-create-1"}
    body = {"title": "Supplier review", "purpose_code": "compliance"}
    with TestClient(api_bundle.public) as client:
        first = client.post("/v1/cases", json=body, headers=headers)
        second = client.post("/v1/cases", json=body, headers=headers)
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json() == second.json()


def test_idempotency_key_reuse_with_different_case_conflicts(api_bundle) -> None:
    headers = {**api_bundle.auth, "Idempotency-Key": "case-create-conflict"}
    with TestClient(api_bundle.public) as client:
        first = client.post(
            "/v1/cases",
            json={"title": "First", "purpose_code": "compliance"},
            headers=headers,
        )
        second = client.post(
            "/v1/cases",
            json={"title": "Different", "purpose_code": "compliance"},
            headers=headers,
        )
    assert first.status_code == 201
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "CONFLICT"


def test_report_creation_replays_same_server_owned_id(api_bundle) -> None:
    first = _create_report(api_bundle, "report-idem-1")
    second = _create_report(api_bundle, "report-idem-1")
    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["report_id"] == second.json()["report_id"]


def test_agent_run_uses_p05_generated_id(api_bundle) -> None:
    with TestClient(api_bundle.public) as client:
        response = client.post(
            "/v1/agent/runs",
            json={"question": "What is supported?", "purpose_code": "investment_analysis"},
            headers={**api_bundle.auth, "Idempotency-Key": "agent-run-1"},
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["agent_run_id"].startswith("agent_")
    assert payload["status"] == "insufficient_evidence"


def test_report_artifact_stream_and_etag(api_bundle) -> None:
    etag = '"' + "a" * 64 + '"'
    with TestClient(api_bundle.public) as client:
        first = client.get("/v1/reports/report-test/artifacts/pdf", headers=api_bundle.auth)
        cached = client.get(
            "/v1/reports/report-test/artifacts/pdf",
            headers={**api_bundle.auth, "If-None-Match": etag},
        )
    assert first.status_code == 200
    assert first.content == b"%PDF-x"
    assert first.headers["etag"] == etag
    assert first.headers["content-type"].startswith("application/pdf")
    assert cached.status_code == 304
    assert cached.content == b""


def test_invalid_callback_signature_is_rejected(api_bundle) -> None:
    report = _create_report(api_bundle, "report-callback-invalid").json()
    body = {
        "report_id": report["report_id"],
        "dagster_run_id": "dagster-1",
        "idempotency_key": "callback-running-1",
        "occurred_at": "2026-08-27T12:00:00Z",
    }
    with TestClient(api_bundle.internal) as client:
        response = client.post(
            f"/internal/v1/reports/{report['report_id']}:running",
            json=body,
            headers={
                "X-CPDI-Internal-Signature": "v1=" + "0" * 64,
                "X-CPDI-Run-Id": "dagster-1",
            },
        )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "SIGNATURE_INVALID"


def test_valid_callback_is_idempotent_and_marks_running(api_bundle) -> None:
    report = _create_report(api_bundle, "report-callback-valid").json()
    path = f"/internal/v1/reports/{report['report_id']}:running"
    payload = {
        "report_id": report["report_id"],
        "dagster_run_id": "dagster-2",
        "idempotency_key": "callback-running-2",
        "occurred_at": "2026-08-27T12:00:00Z",
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    signer = CallbackSigner(b"c" * 32)
    headers = {
        "Content-Type": "application/json",
        "X-CPDI-Internal-Signature": signer.sign("dagster-2", "POST", path, raw),
        "X-CPDI-Run-Id": "dagster-2",
    }
    with TestClient(api_bundle.internal) as client:
        first = client.post(path, content=raw, headers=headers)
        replay = client.post(path, content=raw, headers=headers)
    assert first.status_code == 200
    assert replay.status_code == 200
    assert first.json()["status"] == "running"
    assert replay.json() == first.json()


def test_signed_callback_identity_mismatch_conflicts(api_bundle) -> None:
    report = _create_report(api_bundle, "report-callback-mismatch").json()
    path = f"/internal/v1/reports/{report['report_id']}:running"
    payload = {
        "report_id": report["report_id"],
        "dagster_run_id": "different-run",
        "idempotency_key": "callback-running-3",
        "occurred_at": "2026-08-27T12:00:00Z",
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()
    signer = CallbackSigner(b"c" * 32)
    with TestClient(api_bundle.internal) as client:
        response = client.post(
            path,
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-CPDI-Internal-Signature": signer.sign("dagster-3", "POST", path, raw),
                "X-CPDI-Run-Id": "dagster-3",
            },
        )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CALLBACK_ID_MISMATCH"


def test_internal_health_details_are_only_on_private_listener(api_bundle) -> None:
    with TestClient(api_bundle.public) as public, TestClient(api_bundle.internal) as private:
        assert public.get("/internal/health/details").status_code == 404
        response = private.get("/internal/health/details")
    assert response.status_code == 200
    assert response.json()["live"]["release_id"] == "release-test"
