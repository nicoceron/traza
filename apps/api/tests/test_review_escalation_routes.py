"""Normal credentials, real private records and exact workflow operation recovery."""

from datetime import UTC, datetime

from fastapi.testclient import TestClient
from tenant_isolation_support import context, credentials
from test_policy_routes import policy_body

from cpdi_contracts import CreateApiClientRequest, canonical_json_hash
from cpdi_contracts.workflows import CreateWorkRequest, WorkContent, WorkEvidence, WorkScope


def test_escalation_exact_actor_tenant_receipt_and_revoked_assignee(api_bundle):
    bundle = api_bundle
    owner = credentials(bundle, "tenant-a", "admin-a")
    foreign = credentials(bundle, "tenant-b", "admin-b")
    with TestClient(bundle.public, base_url="https://api.example.test") as client:
        actor = client.get("/v1/me", headers=owner).json()["principal_id"]
        admin = context("tenant-a", "admin-a", "isolated-reviewer-credential")
        with bundle.state.write(admin) as session:
            issued = session.principals.create_api_client(
                CreateApiClientRequest(
                    tenant_id="tenant-a",
                    display_name="Isolated assigned reviewer",
                    roles=["reviewer"],
                ),
                admin,
            )
        reviewer = issued.client.api_client_id
        review_auth = {"Authorization": "Bearer " + issued.bearer_token.get_secret_value()}
        ctx = context("tenant-a", actor, "isolated-owned-relationship")
        payload = {"name": "Isolated tenant-only subject"}
        with bundle.state.write(ctx) as session:
            original = session.workflows.create(
                CreateWorkRequest(
                    kind="relationship",
                    title="Isolated review",
                    candidate_ids=["company-candidate-" + "a" * 64],
                    content=WorkContent(
                        owner=actor,
                        scope=WorkScope(
                            question="Review retained identity",
                            geography="National",
                            as_of="2026-08-27",
                        ),
                    ),
                ),
                [
                    WorkEvidence(
                        evidence_id="source-one",
                        kind="directory",
                        source_identity="isolated-source",
                        source_revision="r1",
                        observed_at=datetime(2026, 8, 27, tzinfo=UTC),
                        complete=True,
                        payload=payload,
                        sha256=canonical_json_hash(payload),
                    )
                ],
                ctx,
            )
        draft = client.post(
            "/v1/policies",
            json=policy_body(),
            headers={**owner, "Idempotency-Key": "escalation-policy"},
        )
        assert draft.status_code == 201, draft.text
        policy = draft.json()
        published = client.post(
            f"/v1/policies/{policy['policy_id']}/publish",
            json={
                "expected_revision": policy["revision"],
                "content_sha256": canonical_json_hash(policy["content"]),
            },
            headers={**owner, "Idempotency-Key": "escalation-publish"},
        )
        assert published.status_code == 200, published.text
        policy = published.json()
        path = f"/v1/workflows/{original.case_id}"
        applied = client.post(
            path + "/policy",
            json={
                "expected_revision": original.revision,
                "policy_id": policy["policy_id"],
                "policy_revision": policy["revision"],
                "policy_sha256": policy["sha256"],
            },
            headers={**owner, "Idempotency-Key": "escalation-apply"},
        )
        assert applied.status_code == 200, applied.text
        before = applied.json()
        body = {
            "expected_revision": before["revision"],
            "expected_sha256": before["sha256"],
            "check_id": before["content"]["checks"][0]["check_id"],
            "check_sha256": canonical_json_hash(before["content"]["checks"][0]),
            "assignee": reviewer,
            "due_date": "2026-09-01",
            "reason": "Review the exact retained unavailable check",
        }
        endpoint = path + "/review-escalations"
        key = "escalation-original-operation"
        assert client.post(
            endpoint, json=body, headers={**foreign, "Idempotency-Key": "foreign-command"}
        ).status_code in {403, 404}
        assert (
            client.post(
                endpoint + "?extra=1", json=body, headers={**owner, "Idempotency-Key": key}
            ).status_code
            == 400
        )
        accepted = client.post(endpoint, json=body, headers={**owner, "Idempotency-Key": key})
        assert accepted.status_code == 200, accepted.text
        assert "no-store" in accepted.headers["cache-control"]
        work = accepted.json()
        digest = canonical_json_hash(
            {"action": "escalation.request:" + original.case_id, "body": body}
        )
        # Treat the accepted body as lost. Recovery uses the normal actor-bound
        # receipt and an exact retained revision readback.
        operation = f"/v1/workflow-operations/{key}?request_sha256={digest}"
        assert client.get(operation, headers=foreign).status_code in {403, 404}
        assert client.get(operation, headers=review_auth).status_code == 409
        assert client.get(operation, headers=owner).json() == work
        assert client.get(path + f"?revision={work['revision']}", headers=owner).json() == work
        assert (
            client.post(endpoint, json=body, headers={**owner, "Idempotency-Key": key}).json()
            == work
        )
        task = work["content"]["tasks"][0]
        command = {
            "expected_revision": work["revision"],
            "expected_sha256": work["sha256"],
            "action": "resolve",
            "reason": "The requested evidence is still unavailable",
            "review": "needs_information",
            "receipt": "isolated-review-receipt",
        }
        task_path = endpoint + "/" + task["task_id"]
        assert (
            client.post(
                task_path,
                json=command,
                headers={**foreign, "Idempotency-Key": "foreign-task-command"},
            ).status_code
            in {403, 404}
        )
        assert client.get(path, headers=owner).json() == work
        assert (
            client.post(
                task_path, json=command, headers={**owner, "Idempotency-Key": "unassigned-resolver"}
            ).status_code
            == 403
        )
        resolved = client.post(
            task_path, json=command, headers={**review_auth, "Idempotency-Key": "assigned-resolver"}
        )
        assert resolved.status_code == 200, resolved.text
        assert resolved.json()["content"]["decision"]["disposition"] == "pending"
        assert resolved.json()["content"]["tasks"][0]["status"] == "done"
        revoke = context("tenant-a", "admin-a", "revoke-escalation-assignee")
        with bundle.state.write(revoke) as session:
            session.principals.revoke_api_client(reviewer, revoke)
        assert client.get(path, headers=review_auth).status_code == 401
        assert client.get(path + f"?revision={before['revision']}", headers=owner).json() == before
