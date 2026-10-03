"""Submitted request and retention IDs cannot cross real tenant principals."""

from fastapi.testclient import TestClient
from tenant_isolation_support import ORIGIN, credentials, read_pair, work, write_pair
from test_document_retention_routes import submitted
from test_document_routes import documents_bundle

from cpdi_contracts import canonical_json_hash

__all__ = ["documents_bundle"]


def test_submitted_request_template_and_retention_receipt_isolation(documents_bundle):
    env = documents_bundle()
    owner = credentials(env.bundle, "tenant-a", "admin-a")
    foreign = credentials(env.bundle, "tenant-b", "admin-b")
    other = work(env.bundle)
    with TestClient(env.public, base_url=ORIGIN) as client:
        client.isolation_state = env.state
        case, document_id, submission = submitted(env, client, owner)
        assert client.get(f"/v1/workflows/{other.case_id}", headers=foreign).status_code == 200
        requests = client.get(
            "/v1/kyb/requests", params={"case_id": case.case_id}, headers=owner
        ).json()
        request = requests["items"][0]["request"]
        request_id = request["request_id"]
        template_id = request["template_id"]
        for operation_id, path, params in (
            ("kyb.request", f"/v1/kyb/requests/{request_id}", None),
            ("kyb.submission", f"/v1/kyb/requests/{request_id}/submission", None),
            ("kyb.requests", "/v1/kyb/requests", {"case_id": case.case_id}),
            ("kyb.template", f"/v1/kyb/templates/{template_id}", None),
            ("kyb.template_history", f"/v1/kyb/templates/{template_id}/history", None),
        ):
            read_pair(client, operation_id, path, owner, foreign, params=params)
        template = client.get(f"/v1/kyb/templates/{template_id}", headers=owner).json()
        draft = write_pair(
            client,
            "kyb.template_draft",
            f"/v1/kyb/templates/{template_id}/draft",
            owner,
            foreign,
            body={"expected_revision": template["revision"], "content": template["content"]},
        ).json()
        write_pair(
            client,
            "kyb.template_publish",
            f"/v1/kyb/templates/{template_id}/publish",
            owner,
            foreign,
            body={
                "expected_revision": draft["revision"],
                "content_sha256": canonical_json_hash(draft["content"]),
            },
        )
        write_pair(
            client,
            "lifecycle.update",
            f"/v1/lifecycle/cases/{case.case_id}",
            owner,
            foreign,
            body={
                "expected_version": 0,
                "access": "restricted",
                "retain_until": "2026-01-01T00:00:00Z",
                "reason": "Isolated submitted document retention period ended.",
            },
        )
        base = f"/v1/lifecycle/documents/{document_id}"
        for operation_id, path in (
            ("document_retention.documents", f"/v1/lifecycle/cases/{case.case_id}/documents"),
            ("document_retention.metadata", base),
            ("document_retention.plan", base + "/retention-plan"),
        ):
            read_pair(client, operation_id, path, owner, foreign)
        plan = client.get(base + "/retention-plan", headers=owner).json()
        assert plan["eligible"]
        body = {
            "expected_revision": plan["document_revision"],
            "plan_sha256": plan["sha256"],
            "confirm_document_id": document_id,
            "reason": "Remove only the isolated expired submission object.",
        }
        result = write_pair(
            client,
            "document_retention.retire",
            base + "/retire",
            owner,
            foreign,
            body=body,
            key="isolation-retire",
        ).json()
        assert (
            result["document"]["deletion"]["retention"]["submission_sha256"] == submission["sha256"]
        )
        read_pair(
            client,
            "document_retention.operation",
            "/v1/lifecycle/document-operations/isolation-retire",
            owner,
            foreign,
            params={
                "request_sha256": canonical_json_hash(
                    {"action": "document.retention:" + document_id, "body": body}
                )
            },
        )
