"""Normal public API retains exact KYB lineage while its managed file is removed."""

from document_support import multipart, pdf_bytes
from fastapi.testclient import TestClient
from test_document_routes import documents_bundle, make_case, principal_token
from test_kyb_routes import ORIGIN, issue, publish

from cpdi_contracts import canonical_json_hash

__all__ = ["documents_bundle"]


def submitted(env, client, admin):
    work = make_case(env)
    link = issue(client, env.auth, work, publish(client, admin)).json()["link"]
    visitor = TestClient(env.public, base_url="https://api.example.test")
    opened = visitor.post(
        "/v1/submissions/exchange",
        json={"token": link.split("#request=")[1]},
        headers={"Origin": ORIGIN},
    )
    assert opened.status_code == 200, opened.text
    visitor.headers["Cookie"] = opened.headers["set-cookie"].split(";", 1)[0]
    draft = visitor.post(
        "/v1/submissions/current/draft",
        json={
            "expected_version": 0,
            "content": {
                "values": {"legal_name": "Isolated supplier", "import_license": "Fixture license"}
            },
        },
        headers={"Origin": ORIGIN, "Idempotency-Key": "retention-draft"},
    )
    assert draft.status_code == 200, draft.text
    data, header = multipart(
        {"requirement_key": "chamber_certificate"},
        "fixture.pdf",
        "application/pdf",
        pdf_bytes(["Private retained fixture text"]),
    )
    uploaded = visitor.post(
        "/v1/submissions/current/documents",
        content=data,
        headers={"Origin": ORIGIN, "Content-Type": header, "Idempotency-Key": "retention-upload"},
    )
    assert uploaded.status_code == 201, uploaded.text
    document_id = uploaded.json()["documents"][0]["document_id"]
    current = visitor.get("/v1/submissions/current").json()
    receipt = visitor.post(
        "/v1/submissions/current/submit",
        json={
            "expected_draft_version": current["draft_version"],
            "draft_sha256": current["draft_sha256"],
            "attestation": {
                "signer_name": "Fixture signer",
                "signer_role": "Representative",
                "accepted": True,
            },
        },
        headers={"Origin": ORIGIN, "Idempotency-Key": "retention-submit"},
    )
    assert receipt.status_code == 200, receipt.text
    visitor.close()
    return work, document_id, receipt.json()


def test_submitted_retention_closed_queries_exact_receipt_and_actual_object_removal(
    documents_bundle,
):
    env = documents_bundle()
    admin = principal_token(env, "workspace_admin", "retention-operator")
    with TestClient(env.public, base_url="https://api.example.test") as client:
        work, document_id, submission = submitted(env, client, admin)
        doc_path = f"/v1/lifecycle/documents/{document_id}"
        original = client.get(doc_path, headers=admin).json()["document"]
        assert original["object"]["key"] in env.store.objects
        assert client.get(doc_path + "/retention-plan?unknown=x", headers=admin).status_code == 400
        restricted = client.post(
            f"/v1/lifecycle/cases/{work.case_id}",
            json={
                "expected_version": 0,
                "access": "restricted",
                "retain_until": "2026-01-01T00:00:00Z",
                "reason": "The retained fixture period has concluded.",
            },
            headers={**admin, "Idempotency-Key": "restrict-retention"},
        )
        assert restricted.status_code == 200, restricted.text
        assert client.get(f"/v1/documents/{document_id}", headers=admin).status_code == 404
        listed = client.get(f"/v1/lifecycle/cases/{work.case_id}/documents", headers=admin)
        assert listed.status_code == 200 and listed.json()["items"][0]["display_name"] is None
        preview = client.get(doc_path + "/retention-plan", headers=admin).json()
        assert preview["eligible"]
        request = {
            "expected_revision": preview["document_revision"],
            "plan_sha256": preview["sha256"],
            "confirm_document_id": document_id,
            "reason": "Remove only this expired submitted fixture.",
        }
        headers = {**admin, "Idempotency-Key": "retire-submitted-fixture"}
        accepted = client.post(doc_path + "/retire", json=request, headers=headers)
        assert accepted.status_code == 200, accepted.text
        retained = accepted.json()
        assert not retained["document"]["deletion"]["object_deleted"]
        assert (
            retained["document"]["deletion"]["retention"]["submission_sha256"]
            == submission["sha256"]
        )
        assert original["object"]["key"] not in env.store.objects
        current = client.get(doc_path, headers=admin)
        assert current.json()["document"]["deletion"]["object_deleted"]
        assert "no-store" in current.headers["cache-control"]
        assert client.post(doc_path + "/retire", json=request, headers=headers).json() == retained
        digest = canonical_json_hash(
            {"action": "document.retention:" + document_id, "body": request}
        )
        op_path = "/v1/lifecycle/document-operations/retire-submitted-fixture"
        operation = client.get(op_path, params={"request_sha256": digest}, headers=admin)
        assert operation.status_code == 200, operation.text
        exact = client.get(
            doc_path, params={"revision": operation.json()["revision"]}, headers=admin
        )
        assert exact.json() == retained
        assert (
            client.get(op_path, params={"request_sha256": "a" * 64}, headers=admin).status_code
            == 409
        )
        assert (
            client.get(op_path, params={"request_sha256": digest}, headers=env.auth).status_code
            == 403
        )
        assert (
            client.get(doc_path, params={"revision": original["revision"]}, headers=admin).json()[
                "document"
            ]
            == original
        )
