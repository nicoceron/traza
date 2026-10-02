"""Actual tenant administrators, retained drafts, policy and feedback operation receipts."""

from fastapi.testclient import TestClient
from tenant_isolation_support import (
    ORIGIN,
    call,
    collection_pair,
    credentials,
    read_pair,
    work,
    write_pair,
)
from test_policy_routes import policy_body

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.feedback import SubmitFeedback
from cpdi_contracts.policy import PolicyContent
from cpdi_contracts.support import SubmitSupportRequest
from cpdi_contracts.workspace import DraftTarget, SaveDraft, draft_id_for


def test_draft_policy_feedback_support_and_service_account_ids(api_bundle):
    owner = credentials(api_bundle, "tenant-a", "admin-a")
    foreign = credentials(api_bundle, "tenant-b", "admin-b")
    case = work(api_bundle, "tenant-a", "admin-a")
    other = work(api_bundle)
    with TestClient(api_bundle.public, base_url=ORIGIN) as client:
        client.isolation_state = api_bundle.state
        assert client.get(f"/v1/workflows/{other.case_id}", headers=foreign).status_code == 200
        target = DraftTarget(kind="case_revision", form="workflow", case_id=case.case_id)
        draft_id = draft_id_for(target)
        body = SaveDraft(
            target=target,
            expected_version=0,
            base_revision=case.revision,
            payload={"title": "private-canary-tenant-a", "content": {"note": "private draft"}},
        ).model_dump(mode="json")
        write_pair(
            client,
            "drafts.save",
            f"/v1/drafts/{draft_id}",
            owner,
            foreign,
            body=body,
            key="isolation-draft",
        )
        read_pair(client, "drafts.get", f"/v1/drafts/{draft_id}", owner, foreign)
        read_pair(
            client,
            "drafts.operation",
            "/v1/draft-operations/isolation-draft",
            owner,
            foreign,
            params={
                "request_sha256": canonical_json_hash(
                    {"action": "save", "draft_id": draft_id, "body": body}
                )
            },
        )
        collection_pair(
            client,
            "drafts.list",
            "/v1/drafts",
            owner,
            foreign,
            expected={"draft_id": draft_id},
            foreign_empty=True,
        )
        write_pair(
            client,
            "drafts.discard",
            f"/v1/drafts/{draft_id}/discard",
            owner,
            foreign,
            body={"expected_version": 1},
        )
        body = PolicyContent.model_validate(policy_body()).model_dump(mode="json")
        created = call(
            client, "policies.create", "/v1/policies", owner, body=body, key="isolation-policy"
        )
        assert created.status_code == 201, created.text
        policy = created.json()
        base = f"/v1/policies/{policy['policy_id']}"
        read_pair(client, "policies.get", base, owner, foreign, params={"published_only": "false"})
        read_pair(
            client,
            "policies.operation",
            "/v1/policy-operations/isolation-policy",
            owner,
            foreign,
            params={"request_sha256": canonical_json_hash({"action": "create", "body": body})},
        )
        drafted = write_pair(
            client,
            "policies.draft",
            base + "/draft",
            owner,
            foreign,
            body={"expected_revision": 1, "content": {**body, "name": "private-canary-tenant-a"}},
        ).json()
        write_pair(
            client,
            "policies.publish",
            base + "/publish",
            owner,
            foreign,
            body={
                "expected_revision": drafted["revision"],
                "content_sha256": canonical_json_hash(drafted["content"]),
            },
        )
        read_pair(client, "policies.history", base + "/history", owner, foreign)
        body = SubmitFeedback(
            case_id=case.case_id,
            case_revision=case.revision,
            case_sha256=case.sha256,
            evidence_id=case.evidence[0].evidence_id,
            evidence_sha256=case.evidence[0].sha256,
            category="wrong_meaning",
            explanation="private-canary-tenant-a feedback",
            expected_behavior="Review isolated fixture interpretation",
        ).model_dump(mode="json")
        feedback = write_pair(
            client,
            "feedback.submit",
            "/v1/feedback",
            owner,
            foreign,
            body=body,
            key="isolation-feedback",
            status=201,
        ).json()
        base = f"/v1/feedback/{feedback['feedback_id']}"
        for operation_id, path, params in (
            ("feedback.get", base, None),
            ("feedback.history", base + "/history", None),
            ("feedback.list", "/v1/feedback", {"case_id": case.case_id}),
            (
                "feedback.operation",
                "/v1/feedback-operations/isolation-feedback",
                {"request_sha256": canonical_json_hash({"action": "submit", "body": body})},
            ),
        ):
            read_pair(client, operation_id, path, owner, foreign, params=params)
        write_pair(
            client,
            "feedback.triage",
            base + "/triage",
            owner,
            foreign,
            body={
                "expected_revision": 1,
                "status": "in_review",
                "rationale": "Review fixture separately from source facts",
            },
        )
        body = SubmitSupportRequest(
            category="data_question",
            summary="private-canary-tenant-a",
            description="Isolated private support request",
            case_id=case.case_id,
            feedback_id=feedback["feedback_id"],
        ).model_dump(mode="json")
        support = write_pair(
            client,
            "support.requests.submit",
            "/v1/support/requests",
            owner,
            foreign,
            body=body,
            key="isolation-support",
            status=201,
        ).json()
        base = f"/v1/support/requests/{support['request_id']}"
        for operation_id, path, params in (
            ("support.requests.get", base, None),
            ("support.requests.history", base + "/history", None),
            (
                "support.operation",
                "/v1/support-operations/isolation-support",
                {"request_sha256": canonical_json_hash({"action": "submit", "body": body})},
            ),
        ):
            read_pair(client, operation_id, path, owner, foreign, params=params)
        write_pair(
            client,
            "support.requests.inform",
            base + "/inform",
            owner,
            foreign,
            body={
                "expected_revision": support["revision"],
                "message": "private-canary-tenant-a follow-up",
            },
        )
        created = call(
            client,
            "service_accounts.create",
            "/v1/service-accounts",
            owner,
            body={
                "display_name": "private-canary-tenant-a",
                "scopes": ["case:read"],
                "expires_in_days": 1,
                "reason": "Isolated read integration",
            },
            key="isolation-service",
        )
        assert created.status_code == 201, created.text
        account = created.json()["receipt"]["account"]["api_client_id"]
        for operation_id, path in (
            ("service_accounts.get", f"/v1/service-accounts/{account}"),
            ("service_accounts.operation", "/v1/service-account-operations/isolation-service"),
        ):
            read_pair(client, operation_id, path, owner, foreign)
        collection_pair(
            client,
            "service_accounts.list",
            "/v1/service-accounts",
            owner,
            foreign,
            expected={"api_client_id": account},
            foreign_empty=True,
        )
        write_pair(
            client,
            "service_accounts.revoke",
            f"/v1/service-accounts/{account}/revoke",
            owner,
            foreign,
            body={"reason": "Isolated integration finished"},
        )
        # Real collections exclude the other tenant even when both tenants own cases.
        for operation_id, path, expected in (
            ("cases.list", "/v1/cases", {"case_id": case.case_id}),
            ("workflows.list", "/v1/workflows", {"case_id": case.case_id}),
            ("workspace.case_library", "/v1/case-library", {"case_id": case.case_id}),
            ("policies.list", "/v1/policies", {"policy_id": policy["policy_id"]}),
            (
                "support.requests.list",
                "/v1/support/requests",
                {"request_id": support["request_id"]},
            ),
        ):
            collection_pair(client, operation_id, path, owner, foreign, expected=expected)
