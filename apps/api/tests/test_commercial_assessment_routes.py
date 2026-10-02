"""Actual P05/API commands with synthetic retained purchasing evidence, no upstream calls."""

from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_operations_routes import client_for
from test_opportunity_routes import Reads, save_body

from cpdi_api import create_app
from cpdi_contracts import canonical_json_hash
from cpdi_contracts.workflows import WorkContent, WorkScope


def commercial_case(bundle):
    reads = Reads()
    client = TestClient(
        create_app(bundle.settings, replace(bundle.services, opportunity_reads=reads))
    )
    saved = client.post(
        "/v1/cases/from-opportunity",
        json=save_body(reads),
        headers={**bundle.auth, "Idempotency-Key": str(uuid4())},
    )
    assert saved.status_code == 201, saved.text
    content = WorkContent(
        owner="admin-a",
        scope=WorkScope(
            question="Evaluate cited purchasing scope",
            geography="National",
            as_of="2026-08-27",
            offering_kind="goods",
            specification="CONFIDENTIAL TEST REQUIREMENT",
        ),
    )
    work = client.post(
        "/v1/workflows",
        json={
            "kind": "opportunity",
            "title": "Isolated commercial assessment",
            "opportunity_case_id": saved.json()["case_id"],
            "content": content.model_dump(mode="json"),
        },
        headers={**bundle.auth, "Idempotency-Key": str(uuid4())},
    )
    assert work.status_code == 201, work.text
    value = work.json()
    evidence = value["evidence"][0]
    row = evidence["payload"]["snapshot"]["rows"][0]
    body = {
        "expected_revision": value["revision"],
        "assessment_id": "fit-test",
        "kind": "specification_fit",
        "candidate_evidence_id": None,
        "requirement": "Purchasing requirement",
        "conclusion": "supported",
        "rationale": "Human reading of the selected quote, not automatic capability approval.",
        "certificate": None,
        "citations": [
            {
                "kind": "source_text",
                "evidence_id": evidence["evidence_id"],
                "evidence_sha256": evidence["sha256"],
                "observation_id": row["observation_id"],
                "field": "description",
                "start": 0,
                "end": len(row["description"]),
                "quote_sha256": canonical_json_hash(row["description"]),
            }
        ],
    }
    return client, value, body


def test_assessment_actual_command_replay_receipt_exact_revision_and_authority(api_bundle):
    client, work, body = commercial_case(api_bundle)
    path = f"/v1/workflows/{work['case_id']}/commercial-assessments"
    key = str(uuid4())
    headers = {**api_bundle.auth, "Idempotency-Key": key}
    assert client.post(path, json=body).status_code == 401
    saved = client.post(path, json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    value = saved.json()
    assert value["revision"] == 2
    assert client.post(path, json=body, headers=headers).json() == value
    digest = canonical_json_hash(
        {"action": f"commercial-assessment:{work['case_id']}", "body": body}
    )
    receipt = f"/v1/workflow-operations/{key}?request_sha256={digest}"
    assert client.get(receipt, headers=api_bundle.auth).json() == value
    view = client.get(path + "?revision=2", headers=api_bundle.auth)
    assert view.status_code == 200, view.text
    assert view.json()["work_sha256"] == value["sha256"]
    assert view.json()["items"][0]["status"] == "current_human_assessment"
    assert client.get(path + "?revision=1", headers=api_bundle.auth).json()["items"] == []
    reader = client_for(api_bundle, "viewer", "commercial-viewer")
    assert client.get(path + "?revision=2", headers=reader).status_code == 200
    assert (
        client.post(
            path, json=body, headers={**reader, "Idempotency-Key": str(uuid4())}
        ).status_code
        == 403
    )
    # Current different actor cannot recover another actor's original command.
    assert client.get(receipt, headers=reader).status_code == 409
    assert (
        client.post(
            path, json=body, headers={**api_bundle.auth, "Idempotency-Key": str(uuid4())}
        ).status_code
        == 409
    )


@pytest.mark.parametrize(
    "query", ["", "?revision=0", "?revision=1&revision=2", "?revision=1&tenant_id=other"]
)
def test_assessment_closed_revision_query(api_bundle, query):
    client, work, _ = commercial_case(api_bundle)
    response = client.get(
        f"/v1/workflows/{work['case_id']}/commercial-assessments" + query, headers=api_bundle.auth
    )
    assert response.status_code in {400, 422}


def test_invalid_citation_rolls_back_before_receipt_and_post_query_refused(api_bundle):
    client, work, body = commercial_case(api_bundle)
    body["citations"][0]["quote_sha256"] = "f" * 64
    key = str(uuid4())
    path = f"/v1/workflows/{work['case_id']}/commercial-assessments"
    result = client.post(path, json=body, headers={**api_bundle.auth, "Idempotency-Key": key})
    assert result.status_code == 400, result.text
    digest = canonical_json_hash(
        {"action": f"commercial-assessment:{work['case_id']}", "body": body}
    )
    assert (
        client.get(
            f"/v1/workflow-operations/{key}?request_sha256={digest}", headers=api_bundle.auth
        ).status_code
        == 404
    )
    assert (
        client.get(f"/v1/workflows/{work['case_id']}", headers=api_bundle.auth).json()["sha256"]
        == work["sha256"]
    )
    assert (
        client.post(
            path + "?revision=1",
            json=body,
            headers={**api_bundle.auth, "Idempotency-Key": str(uuid4())},
        ).status_code
        == 400
    )
