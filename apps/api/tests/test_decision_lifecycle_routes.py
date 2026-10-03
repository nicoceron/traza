"""Signed decision expiry, routing history and queue rules through real middleware."""

import json
from datetime import UTC, date, datetime, timedelta

from fastapi.testclient import TestClient
from tenant_isolation_support import context
from test_policy_routes import policy_body

from cpdi_api import CallbackSigner
from cpdi_contracts import CreateApiClientRequest, ReadContext, canonical_json_hash
from cpdi_contracts.policy import ApplyPolicyRequest, PolicyContent, PublishPolicy
from cpdi_contracts.workflows import (
    CreateWorkRequest,
    DecisionAlternative,
    RefreshWorkRequest,
    UpdateWorkRequest,
    WorkContent,
    WorkDecision,
    WorkEvidence,
    WorkScope,
    WorkTask,
)

PATH = "/internal/v1/decisions:expire"
NOW = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)  # The shared isolated API fixture clock.


def evidence(evidence_id, kind, payload):
    return WorkEvidence(
        evidence_id=evidence_id,
        kind=kind,
        source_identity=f"isolated-{kind}",
        source_revision="isolated-r1",
        observed_at=NOW,
        complete=True,
        payload=payload,
        sha256=canonical_json_hash(payload),
    )


def lapsed_approval(bundle):
    """An isolated case approved by an independent reviewer until the next UTC day."""
    state, admin = bundle.state, context("tenant-a", "admin-a", "lapse-case")
    with state.write(admin) as session:
        work = session.workflows.create(
            CreateWorkRequest(
                kind="relationship",
                title="Isolated dated approval",
                candidate_ids=["company-candidate-" + "c" * 64],
                content=WorkContent(
                    owner="admin-a",
                    scope=WorkScope(question="Review", geography="National", as_of=NOW.date()),
                ),
            ),
            [evidence("directory-subject", "directory", {"name": "Isolated subject"})],
            admin,
        )
    ctx = context("tenant-a", "admin-a", "lapse-policy")
    with state.write(ctx) as session:
        draft = session.policies.create(PolicyContent.model_validate(policy_body()), ctx)
    ctx = context("tenant-a", "admin-a", "lapse-publish")
    with state.write(ctx) as session:
        policy = session.policies.publish(
            draft.policy_id,
            PublishPolicy(
                expected_revision=draft.revision, content_sha256=canonical_json_hash(draft.content)
            ),
            ctx,
        )
    ctx = context("tenant-a", "admin-a", "lapse-apply")
    with state.write(ctx) as session:
        work = session.workflows.apply_policy(
            work.case_id,
            ApplyPolicyRequest(
                expected_revision=work.revision,
                policy_id=policy.policy_id,
                policy_revision=policy.revision,
                policy_sha256=policy.sha256,
            ),
            ctx,
        )
    observed = {
        "check": {
            "source_id": "OFAC_SDN",
            "status": "no_name_candidate",
            "candidates": [],
            "evidence": ["isolated-source"],
        }
    }
    ctx = context("tenant-a", "admin-a", "lapse-screening")
    with state.write(ctx) as session:
        work = session.workflows.capture_screening(
            work.case_id,
            RefreshWorkRequest(expected_revision=work.revision),
            [evidence("screening-observation", "screening", observed)],
            ctx,
        )
    content = work.content.model_copy(deep=True)
    content.scope.relationship, content.scope.activity = "Supplier", "Isolated service"
    ctx = context("tenant-a", "admin-a", "lapse-scope")
    with state.write(ctx) as session:
        # A scope change resets check review, so the review is prepared separately.
        work = session.workflows.update(
            work.case_id, UpdateWorkRequest(expected_revision=work.revision, content=content), ctx
        )
    content = work.content.model_copy(deep=True)
    check = content.checks[0]
    check.identity, check.review = "corroborated", "accepted"
    check.receipt, check.rationale = "Isolated receipt", "Isolated independent assessment"
    check.valid_until = NOW.date() + timedelta(days=1)
    ctx = context("tenant-a", "admin-a", "lapse-prepare")
    with state.write(ctx) as session:
        work = session.workflows.update(
            work.case_id, UpdateWorkRequest(expected_revision=work.revision, content=content), ctx
        )
    ctx = context("tenant-a", "admin-a", "lapse-reviewer")
    with state.write(ctx) as session:
        reviewer = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Isolated reviewer", roles=["reviewer"]
            ),
            ctx,
        ).client.api_client_id
    content = work.content.model_copy(deep=True)
    content.decision = WorkDecision(
        disposition="conditionally_approved",
        rationale="Independent isolated decision",
        conditions="Renew the isolated evidence",
        expires_on=NOW.date() + timedelta(days=1),
        alternatives=[
            DecisionAlternative(
                option="Isolated alternate", rationale="Similar", rejected_reason="No evidence"
            )
        ],
    )
    ctx = context("tenant-a", reviewer, "lapse-approve")
    with state.write(ctx) as session:
        return session.workflows.update(
            work.case_id, UpdateWorkRequest(expected_revision=work.revision, content=content), ctx
        )


def signed(client, body=None, path=PATH, signature=None):
    raw = json.dumps(body or {"limit": 100}, separators=(",", ":"), sort_keys=True).encode()
    raw += b"\n"
    run = "isolated-decision-expiry"
    return client.post(
        path,
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-CPDI-Run-Id": run,
            "X-CPDI-Internal-Signature": signature
            or CallbackSigner(b"c" * 32).sign(run, "POST", PATH, raw),
        },
    )


def test_signed_callback_records_each_lapse_once_as_the_internal_actor(api_bundle):
    approved = lapsed_approval(api_bundle)
    empty = {
        "expired": 0,
        "superseded": 0,
        "blocked": 0,
        "blocked_codes": [],
        "next_cursor": None,
        "index_pending": False,
    }
    with TestClient(api_bundle.internal) as client:
        assert signed(client, signature="v1=" + "0" * 64).status_code in {401, 403}
        assert signed(client).json() == empty
        api_bundle.state._clock.value += timedelta(days=1)
        assert signed(client, path=PATH + "?limit=1").status_code >= 400
        assert signed(client, {"limit": 101}).status_code in {400, 422}
        assert signed(client).json() == {**empty, "expired": 1}
        assert signed(client).json() == empty
    with TestClient(api_bundle.public) as client:
        path = f"/v1/workflows/{approved.case_id}"
        head = client.get(path, headers=api_bundle.auth).json()
        assert head["revision"] == approved.revision + 1
        assert head["content"]["decision"]["disposition"] == "expired"
        assert head["content"]["decision"]["alternatives"][0]["option"] == "Isolated alternate"
        assert (head["updated_by"], head["reopened_reason"]) == (
            "dagster-callback",
            "DECISION_EXPIRED",
        )
        assert head["content"]["tasks"][-1]["owner"] == "admin-a"
        history = client.get(f"{path}/history?limit=2", headers=api_bundle.auth)
        assert history.status_code == 200, history.text
        first = history.json()["items"][0]
        assert (first["reopened_reason"], first["owner_changes"]) == ("DECISION_EXPIRED", [])
    reader = ReadContext(trace_id="isolated-audit", principal_id="admin-a", tenant_id="tenant-a")
    with api_bundle.state.read(reader) as session:
        assert session.audit.verify_chain("tenant-a").status == "pass"


def test_history_route_shows_attributed_owner_and_assignee_changes(api_bundle):
    admin = context("tenant-a", "admin-a", "history-case")
    with api_bundle.state.write(admin) as session:
        work = session.workflows.create(
            CreateWorkRequest(
                kind="market",
                title="Isolated routing history",
                content=WorkContent(
                    owner="admin-a",
                    scope=WorkScope(question="Review", geography="National", as_of=NOW.date()),
                    tasks=[WorkTask(task_id="collect", title="Collect", owner="admin-a")],
                ),
            ),
            [evidence("market-observation", "survey", {"name": "Isolated market"})],
            admin,
        )
        assignee = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Isolated assignee", roles=["analyst"]
            ),
            admin,
        ).client.api_client_id
    content = work.content.model_copy(deep=True)
    content.owner = assignee
    content.tasks[0].owner = assignee
    with TestClient(api_bundle.public) as client:
        response = client.post(
            f"/v1/workflows/{work.case_id}",
            json={
                "expected_revision": work.revision,
                "content": content.model_dump(mode="json"),
            },
            headers={**api_bundle.auth, "Idempotency-Key": "history-reassignment"},
        )
        assert response.status_code == 200, response.text
        actor = response.json()["updated_by"]
        items = client.get(f"/v1/workflows/{work.case_id}/history", headers=api_bundle.auth).json()[
            "items"
        ]
    assert [item["owner_changes"] for item in items] == [
        [
            {"scope": "case", "task_id": None, "before": "admin-a", "after": assignee},
            {"scope": "task", "task_id": "collect", "before": "admin-a", "after": assignee},
        ],
        [],
    ]
    assert items[0]["updated_by"] == actor


def test_queue_page_declares_its_ordering_and_each_items_rule(api_bundle):
    lapsed_approval(api_bundle)
    with TestClient(api_bundle.public) as client:
        page = client.get("/v1/review-queue?assignment=all", headers=api_bundle.auth).json()
    assert page["ordering"] == "case_policy_priority_tier_then_newest_revision_then_case_id/1"
    assert page["default_priority_rule"] == "mandatory_gaps_then_candidate_findings_then_routine/1"
    item = page["items"][0]
    assert (item["priority_rule"], item["priority_tier"], item["priority"]) == (
        "mandatory_gaps_then_candidate_findings_then_routine/1",
        2,
        "routine",
    )
    assert date.fromisoformat(item["updated_at"][:10]) == NOW.date()
