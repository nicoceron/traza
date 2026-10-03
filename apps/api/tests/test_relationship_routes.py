"""HTTP relationship authority over real P05 revisions and synthetic processed pages.

P03/scanner delivery is covered by document tests; these tests use the normal P05
processing protocol and do not claim a scanner or physical artifact proof.
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_operations_routes import client_for

from cpdi_api import create_app
from cpdi_contracts import MutationContext, canonical_json_hash
from cpdi_contracts.documents import (
    DocumentClaim,
    ExtractedPage,
    ExtractionOutcome,
    RecordExtraction,
    ScanOutcome,
    StoredObject,
)
from cpdi_contracts.relationship_assertions import RecordRelationship
from cpdi_contracts.workflows import CreateWorkRequest, WorkContent, WorkEvidence

TEXT = "Synthetic supplier operates the Isolated Site. This is a human declaration."


def context(key, *, worker=False):
    return MutationContext(
        trace_id="relationship-route-test",
        tenant_id=None if worker else "tenant-a",
        principal_id="dagster-callback" if worker else "admin-a",
        purpose_code="document_processing" if worker else "test",
        idempotency_key=key,
    )


def prepared(bundle):
    payload = {
        "candidate_id": "company-candidate-" + "a" * 64,
        "name": "Synthetic supplier",
        "revision_id": "test-v1",
        "identifier_scheme": "NIT_CO_BASE",
        "source_ids": ["test-only:directory"],
        "evidence_page_sha256": ["e" * 64],
    }
    ctx = context("relationship-route-case")
    with bundle.state.write(ctx) as session:
        work = session.workflows.create(
            CreateWorkRequest(
                kind="relationship",
                title="Isolated private assertion",
                candidate_ids=[payload["candidate_id"]],
                content=WorkContent(
                    owner="admin-a",
                    scope={
                        "question": "Assess a private supplier declaration",
                        "geography": "National",
                        "as_of": "2026-08-27",
                    },
                ),
            ),
            [
                WorkEvidence(
                    evidence_id="directory-one",
                    kind="directory",
                    source_identity=payload["candidate_id"],
                    source_revision="test-v1",
                    observed_at=datetime(2026, 8, 27, tzinfo=UTC),
                    complete=True,
                    payload=payload,
                    sha256=canonical_json_hash(payload),
                )
            ],
            ctx,
        )
    ctx = context("relationship-route-upload")
    with bundle.state.write(ctx) as session:
        binding = session.documents.tenant_binding(work.case_id, "customer_record", ctx)
        upload_id, _, _ = session.documents.reserve(
            binding,
            "a" * 64,
            30,
            "application/pdf",
            lambda tenant, doc, sha, size: StoredObject(
                bucket="test",
                key=f"tenant-documents/{tenant}/{doc}/{sha}.bin",
                sha256=sha,
                size_bytes=size,
            ),
            ctx,
        )
        session.documents.commit_upload(
            upload_id, binding, "synthetic.pdf", "d" * 64, ctx, scanner_configured=True
        )
    for number in range(2):
        ctx = context(f"relationship-route-worker-{number}", worker=True)
        with bundle.state.write(ctx) as session:
            tickets = session.documents.due(ctx).items
        assert len(tickets) == 1
        with bundle.state.write(ctx) as session:
            claim = session.documents.claim(tickets[0], ctx)
            assert isinstance(claim, DocumentClaim)
            outcome = (
                ScanOutcome(outcome="clean", engine="isolated test scanner")
                if number == 0
                else ExtractionOutcome(
                    status="completed",
                    page_count=1,
                    pages=[ExtractedPage(page_number=1, text=TEXT, truncated=False)],
                )
            )
            session.documents.complete(claim, outcome, ctx)
    ctx = context("relationship-route-extraction")
    with bundle.state.write(ctx) as session:
        document = session.documents.get(claim.subject_id, ctx).document
        extract = session.documents.record_extraction(
            RecordExtraction(
                document_id=document.document_id,
                document_revision=document.revision,
                document_sha256=document.sha256,
                page_number=1,
                method="text_layer_span",
                start=0,
                end=len(TEXT),
                quote=TEXT,
                label="Declared site",
                value="Isolated Site",
            ),
            ctx,
        ).extraction
    citation = {
        "kind": "document_extraction",
        "document_id": document.document_id,
        "document_revision": document.revision,
        "document_sha256": document.sha256,
        "extraction_id": extract.extraction_id,
        "extraction_revision": extract.revision,
        "extraction_sha256": extract.sha256,
    }
    body = RecordRelationship(
        expected_revision=work.revision,
        expected_sha256=work.sha256,
        assertion_id="declared-site",
        terms={
            "source": {
                "kind": "directory",
                "evidence_id": "directory-one",
                "evidence_sha256": work.evidence[0].sha256,
            },
            "target": {"kind": "document", "entity_kind": "site", "citation": citation},
            "relation": "operates_at",
            "as_of": "2026-08-27",
        },
        citations=[citation],
        rationale="Human statement only, not ownership or legal verification.",
    ).model_dump(mode="json")
    return (
        TestClient(
            create_app(
                bundle.settings.model_copy(update={"max_request_bytes": 60000}), bundle.services
            )
        ),
        work,
        body,
    )


def test_exact_receipt_current_labels_closed_query_and_actor_authority(api_bundle):
    client, work, body = prepared(api_bundle)
    path = f"/v1/workflows/{work.case_id}/relationships"
    key = str(uuid4())
    headers = {**api_bundle.auth, "Idempotency-Key": key}
    assert client.post(path, json=body).status_code == 401
    saved = client.post(path, json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    assert saved.headers["Cache-Control"] == "no-store, private"
    result = saved.json()
    assert result["revision"] == 2
    replayed = client.post(path, json=body, headers=headers)
    assert replayed.status_code == 200, replayed.text
    assert replayed.headers["Cache-Control"] == "no-store, private"
    assert replayed.json() == result
    digest = canonical_json_hash({"action": f"relationship-record:{work.case_id}", "body": body})
    receipt = f"/v1/workflow-operations/{key}?request_sha256={digest}"
    assert client.get(receipt, headers=api_bundle.auth).json() == result
    view = client.get(path + "?revision=2", headers=api_bundle.auth)
    assert view.status_code == 200, view.text
    assert view.headers["Cache-Control"] == "no-store, private"
    assert view.json()["items"][0]["quotes"] == [TEXT]
    assert view.json()["work_sha256"] == result["sha256"]
    assert client.get(path + "?revision=1", headers=api_bundle.auth).json()["items"] == []
    reader = client_for(api_bundle, "viewer", "relationship-viewer")
    assert client.get(path + "?revision=2", headers=reader).status_code == 200
    assert client.get(receipt, headers=reader).status_code == 409
    assert (
        client.post(
            path, json=body, headers={**reader, "Idempotency-Key": str(uuid4())}
        ).status_code
        == 403
    )
    assert (
        client.post(
            path, json=body, headers={**api_bundle.auth, "Idempotency-Key": str(uuid4())}
        ).status_code
        == 409
    )
    assert client.post(path + "?revision=1", json=body, headers=headers).status_code == 400
    for query in ("", "?revision=0", "?revision=1&revision=2", "?revision=1&tenant_id=other"):
        assert client.get(path + query, headers=api_bundle.auth).status_code in {400, 422}


@pytest.mark.parametrize("fault", ["document_hash", "directory_hash"])
def test_refused_support_has_no_work_receipt(api_bundle, fault):
    client, work, body = prepared(api_bundle)
    if fault == "document_hash":
        body["terms"]["target"]["citation"]["document_sha256"] = "f" * 64
    else:
        body["terms"]["source"]["evidence_sha256"] = "f" * 64
    path = f"/v1/workflows/{work.case_id}/relationships"
    key = str(uuid4())
    response = client.post(path, json=body, headers={**api_bundle.auth, "Idempotency-Key": key})
    assert response.status_code in {400, 409}, response.text
    digest = canonical_json_hash({"action": f"relationship-record:{work.case_id}", "body": body})
    assert (
        client.get(
            f"/v1/workflow-operations/{key}?request_sha256={digest}", headers=api_bundle.auth
        ).status_code
        == 404
    )
    assert (
        client.get(f"/v1/workflows/{work.case_id}", headers=api_bundle.auth).json()["sha256"]
        == work.sha256
    )


def test_review_and_withdraw_success_and_replay_are_private(api_bundle):
    client, work, body = prepared(api_bundle)
    path = f"/v1/workflows/{work.case_id}/relationships"
    saved = client.post(
        path, json=body, headers={**api_bundle.auth, "Idempotency-Key": str(uuid4())}
    )
    assert saved.status_code == 200, saved.text
    result = saved.json()
    reviewer = client_for(api_bundle, "reviewer", "relationship-cache-reviewer")
    for action, actor in (("review", reviewer), ("withdraw", api_bundle.auth)):
        command = {
            "expected_revision": result["revision"],
            "expected_sha256": result["sha256"],
            "assertion_sha256": result["content"]["relationship_assertions"][0]["sha256"],
            "rationale": "Explicit isolated human action retains the historical assertion.",
        }
        if action == "review":
            command["review"] = "disputed"
        headers = {**actor, "Idempotency-Key": str(uuid4())}
        endpoint = path + "/declared-site/" + action
        response = client.post(endpoint, json=command, headers=headers)
        assert response.status_code == 200, response.text
        assert response.headers["Cache-Control"] == "no-store, private"
        result = response.json()
        replayed = client.post(endpoint, json=command, headers=headers)
        assert replayed.status_code == 200, replayed.text
        assert replayed.headers["Cache-Control"] == "no-store, private"
        assert replayed.json() == result
