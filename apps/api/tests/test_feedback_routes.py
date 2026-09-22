"""Actual authenticated routes with isolated retained evidence, no live source writes."""

from datetime import UTC, datetime

from fastapi.testclient import TestClient

from cpdi_contracts import MutationContext, canonical_json_hash
from cpdi_contracts.workflows import CreateWorkRequest, WorkContent, WorkEvidence, WorkScope


def test_feedback_binds_exact_evidence_and_has_no_correction_side_effect(api_bundle):
    ctx = MutationContext(
        trace_id="feedback-test",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="test",
        idempotency_key="feedback-source-case",
    )
    payload = {"isolated_test": "not a production observation"}
    evidence = WorkEvidence(
        evidence_id="test-evidence",
        kind="market",
        source_identity="test-only",
        source_revision="test-one",
        observed_at=datetime(2026, 8, 27, tzinfo=UTC),
        complete=False,
        payload=payload,
        sha256=canonical_json_hash(payload),
    )
    with api_bundle.state.write(ctx) as session:
        work = session.workflows.create(
            CreateWorkRequest(
                kind="market",
                title="Isolated feedback test",
                content=WorkContent(
                    owner="admin-a",
                    scope=WorkScope(
                        question="Isolated test question", geography="Test only", as_of="2026-08-27"
                    ),
                ),
            ),
            [evidence],
            ctx,
        )
    body = dict(
        case_id=work.case_id,
        case_revision=work.revision,
        case_sha256=work.sha256,
        evidence_id=evidence.evidence_id,
        evidence_sha256=evidence.sha256,
        category="wrong_meaning",
        explanation="The isolated example uses the wrong basis",
        expected_behavior="Preserve the original and review separately",
    )
    headers = {**api_bundle.auth, "Idempotency-Key": "feedback-submit-test"}
    with TestClient(api_bundle.public, base_url="https://api.example.test") as client:
        response = client.post("/v1/feedback", json=body, headers=headers)
        assert response.status_code == 201, response.text
        first = response.json()
        assert client.post("/v1/feedback", json=body, headers=headers).json() == first
        assert client.get(
            "/v1/feedback", params={"case_id": work.case_id}, headers=api_bundle.auth
        ).json()["items"] == [first]
        assert (
            client.get(
                "/v1/feedback",
                params={"case_id": work.case_id, "unbounded": "true"},
                headers=api_bundle.auth,
            ).status_code
            == 400
        )
        assert client.get(f"/v1/feedback/{first['feedback_id']}").status_code == 401
        denied = client.post(
            f"/v1/feedback/{first['feedback_id']}/triage",
            json={
                "expected_revision": 1,
                "status": "resolved",
                "rationale": "Unauthorized reviewer",
            },
            headers={**api_bundle.auth, "Idempotency-Key": "feedback-review-test"},
        )
        assert denied.status_code == 403, denied.text
        changed = client.post(
            "/v1/feedback",
            json={**body, "evidence_sha256": "0" * 64},
            headers={**api_bundle.auth, "Idempotency-Key": "feedback-mismatch-test"},
        )
        assert changed.status_code == 409
        assert (
            client.get(f"/v1/workflows/{work.case_id}", headers=api_bundle.auth).json()["sha256"]
            == work.sha256
        )
