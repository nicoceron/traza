"""Decision accountability over time against real isolated P05 state, never live records."""

import json
from datetime import date, timedelta

import pytest
from test_app_state import initialized_state, mutation, read
from test_policies import content as policy_content, publish
from test_policy_review_regressions import make_reviewer, observation, refresh, review_content
from test_workflow_policy import prepared
from test_workflows import create, save

from cpdi_app_state.review_queue import ReviewQueueRepository
from cpdi_app_state.sqlite import utc_text
from cpdi_contracts import (
    ContractViolation,
    CreateApiClientRequest,
    Forbidden,
    MutationContext,
    ReadContext,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.decision_expiry import expiry_operation_key, expiry_task_id
from cpdi_contracts.lifecycle import LifecycleCommand
from cpdi_contracts.policy import ApplyPolicyRequest
from cpdi_contracts.review_queue import QueueFilters
from cpdi_contracts.workflows import (
    DecisionAlternative,
    OwnerChange,
    UpdateWorkRequest,
    WorkDecision,
    WorkRevision,
    WorkTask,
)

ALTERNATIVE = {
    "option": "Isolated alternate supplier",
    "rationale": "Comparable delivery terms in the test scope",
    "rejected_reason": "No customer quotation retained for it",
}


def events(state, event_type):
    with state._database.connection() as db:
        rows = db.execute(
            "SELECT payload_json FROM audit_audit_event "
            "WHERE json_extract(payload_json,'$.event.event_type')=? ORDER BY sequence",
            (event_type,),
        ).fetchall()
    return [json.loads(row[0]) for row in rows]


def member(state, roles=("analyst",), key="isolated-member"):
    ctx = mutation(key=key)
    with state.write(ctx) as session:
        return session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Isolated member", roles=list(roles)
            ),
            ctx,
        ).client.api_client_id


def system(tenant=None, key="decision-expiry-poll", principal="report-callback"):
    return MutationContext(
        trace_id="trace-test",
        principal_id=principal,
        tenant_id=tenant,
        purpose_code="decision_expiry",
        idempotency_key=key,
    )


def poll(state):
    context = ReadContext(
        trace_id="trace-test",
        principal_id="report-callback",
        tenant_id=None,
        purpose_code="decision_expiry",
    )
    with state.read(context) as session:
        return session.workflows.due_decision_expiries(context, limit=100)


def expire(state, ticket):
    context = system(ticket.tenant_id, expiry_operation_key(ticket))
    with state.write(context) as session:
        return session.workflows.expire_decision(ticket, context)


def approved_case(tmp_path, disposition="conditionally_approved"):
    state, _, _, applied, _ = prepared(tmp_path)
    work = refresh(state, applied)
    scope = work.content.model_copy(deep=True)
    scope.scope.relationship = "Supplier"
    scope.scope.activity = "Isolated test service"
    work = save(state, work, scope, key="prepare-review-context")
    work = save(state, work, review_content(work), key="admin-prepared-source-review")
    reviewer = make_reviewer(state)
    content = work.content.model_copy(deep=True)
    content.decision = WorkDecision(
        disposition=disposition,
        rationale="Independent isolated test decision",
        conditions="Renew the isolated evidence" if disposition != "approved" else "",
        expires_on=date(2026, 8, 28),
        alternatives=[DecisionAlternative(**ALTERNATIVE)],
    )
    context = mutation(principal=reviewer, key="independent-dated-approval")
    with state.write(context) as session:
        approved = session.workflows.update(
            work.case_id,
            UpdateWorkRequest(expected_revision=work.revision, content=content),
            context,
        )
    return state, approved, reviewer


def test_new_free_text_is_refused_while_structured_alternatives_are_retained(tmp_path):
    state = initialized_state(tmp_path)
    work = create(state)
    content = work.content.model_copy(deep=True)
    content.decision = WorkDecision(
        disposition="needs_information", rationale="Isolated", alternatives="Unstructured text"
    )
    with pytest.raises(ContractViolation) as refused:
        save(state, work, content)
    assert refused.value.to_error_detail().code == "DECISION_ALTERNATIVES_STRUCTURED_REQUIRED"
    content.decision.alternatives = [DecisionAlternative(**ALTERNATIVE)]
    saved = save(state, work, content, key="structured-alternatives")
    with state.read(read()) as session:
        stored = session.workflows.get(work.case_id, read())
    assert stored == saved
    assert stored.content.decision.alternatives[0].rejected_reason == ALTERNATIVE["rejected_reason"]


def retain_legacy_revision(state, work, text):
    """A revision as the earlier writer stored it: free-text alternatives in its hash."""
    raw = work.model_dump(mode="json", exclude={"sha256"})
    stamp = utc_text(work.updated_at + timedelta(microseconds=1))
    raw.update(
        revision=work.revision + 1,
        previous_sha256=work.sha256,
        updated_at=stamp,
        decision_by="admin-a",
        decision_at=stamp,
        reopened_reason=None,
    )
    raw["content"]["decision"] = {
        "disposition": "needs_information",
        "rationale": "Legacy retained rationale",
        "alternatives": text,
        "conditions": "",
        "expires_on": None,
    }
    legacy = WorkRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
    ctx = mutation(key="retain-legacy-revision")
    with state.write(ctx) as session:
        session.workflows._r._db.execute(
            "INSERT INTO work_revision VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                legacy.tenant_id,
                legacy.case_id,
                legacy.revision,
                legacy.kind,
                legacy.content.owner,
                stamp,
                "admin-a",
                legacy.sha256,
                canonical_json_dumps(legacy),
            ),
        )
        ReviewQueueRepository(session.workflows._r).project(legacy)
    return legacy


def test_retained_legacy_text_reads_carries_forward_and_converts_explicitly(tmp_path):
    state = initialized_state(tmp_path)
    legacy = retain_legacy_revision(state, create(state), "Isolated earlier free text")
    with state.read(read()) as session:
        assert session.workflows.get(legacy.case_id, read()) == legacy
    carried = legacy.content.model_copy(deep=True)
    carried.note = "Unrelated note on a legacy case"
    kept = save(state, legacy, carried, key="carry-legacy-alternatives")
    assert kept.content.decision == legacy.content.decision
    assert kept.decision_by == "admin-a"
    changed = kept.content.model_copy(deep=True)
    changed.decision.alternatives = "Edited free text"
    with pytest.raises(ContractViolation, match="alternative"):
        save(state, kept, changed, key="edit-legacy-alternatives")
    changed.decision.alternatives = [DecisionAlternative(**ALTERNATIVE)]
    converted = save(state, kept, changed, key="convert-legacy-alternatives")
    assert converted.content.decision.alternatives[0].option == ALTERNATIVE["option"]
    with state.read(read()) as session:
        assert session.workflows.get(legacy.case_id, read(), legacy.revision) == legacy
        assert session.audit.verify_chain("tenant-a").status == "pass"


def test_owner_and_assignee_changes_are_audited_and_shown_in_history(tmp_path):
    state = initialized_state(tmp_path)
    work = create(state)
    content = work.content.model_copy(deep=True)
    content.tasks = [WorkTask(task_id="evidence-task", title="Collect evidence", owner="admin-a")]
    tasked = save(state, work, content, key="add-task")
    assignee = member(state)
    routed = tasked.content.model_copy(deep=True)
    routed.owner = assignee
    routed.tasks[0].owner = assignee
    routed.tasks.append(WorkTask(task_id="new-task", title="Fresh assignment", owner="admin-a"))
    moved = save(state, tasked, routed, key="reassign-owner")
    expected = [
        OwnerChange(scope="case", before="admin-a", after=assignee),
        OwnerChange(scope="task", task_id="evidence-task", before="admin-a", after=assignee),
    ]
    revised = events(state, "case.workflow.revised")
    assert [event["event"]["metadata"].get("owner_changes") for event in revised] == [
        None,
        None,
        [item.model_dump(mode="json") for item in expected],
    ]
    assert revised[-1]["principal_id"] == "admin-a"
    assert revised[-1]["event"]["metadata"]["revision"] == moved.revision
    with state.read(read()) as session:
        history = session.workflows.history(work.case_id, read(), limit=2)
        assert [item.revision for item in history.items] == [3, 2]
        assert history.items[0].owner_changes == expected
        assert history.items[1].owner_changes == []
        tail = session.workflows.history(work.case_id, read(), limit=2, cursor=history.next_cursor)
        assert [(item.revision, item.owner_changes) for item in tail.items] == [(1, [])]
        assert session.audit.verify_chain("tenant-a").status == "pass"


def test_lapsed_approval_expires_through_the_ordinary_writer_exactly_once(tmp_path):
    state, approved, reviewer = approved_case(tmp_path)
    assert poll(state)[0] == []
    state._clock.value += timedelta(days=1)
    tickets, cursor, pending = poll(state)
    assert (len(tickets), cursor, pending) == (1, None, False)
    ticket = tickets[0]
    assert (ticket.revision, ticket.work_sha256) == (approved.revision, approved.sha256)
    receipt = expire(state, ticket)
    assert receipt.outcome == "expired" and receipt.expired_revision == approved.revision + 1
    with state.read(read()) as session:
        head = session.workflows.get(approved.case_id, read())
        assert session.workflows.get(approved.case_id, read(), approved.revision) == approved
        history = session.workflows.history(approved.case_id, read(), limit=1)
        assert session.audit.verify_chain("tenant-a").status == "pass"
        queued = session.review_queue.list(QueueFilters(assignment="all"), read()).items
    assert (head.sha256, head.previous_sha256) == (receipt.expired_sha256, approved.sha256)
    assert head.content.decision.disposition == "expired"
    assert head.content.decision.alternatives == approved.content.decision.alternatives
    assert (head.updated_by, head.decision_by, head.reopened_reason) == (
        "report-callback",
        "report-callback",
        "DECISION_EXPIRED",
    )
    assert head.content.checks == approved.content.checks
    task = head.content.tasks[-1]
    assert (task.task_id, task.owner, task.due_date) == (
        expiry_task_id(ticket),
        "admin-a",
        date(2026, 8, 28),
    )
    assert history.items[0].reopened_reason == "DECISION_EXPIRED"
    assert queued[0].review_state == "expired" and queued[0].decision_expired
    assert any(item.task_id == task.task_id for item in queued[0].tasks)
    expired_event = events(state, "case.decision.expired")
    assert len(expired_event) == 1 and expired_event[0]["principal_id"] == "report-callback"
    assert expired_event[0]["event"]["metadata"]["decision_by"] == reviewer
    assert events(state, "case.workflow.revised")[-1]["event"]["action"] == (
        "internal:decision_expiry"
    )
    # A retried run replays the durable receipt; the new head is no longer due.
    assert expire(state, ticket) == receipt
    assert poll(state)[0] == []
    with state._database.connection() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM work_revision WHERE case_id=?", (approved.case_id,)
            ).fetchone()[0]
            == head.revision
        )


def test_unconditional_dated_approval_also_lapses(tmp_path):
    state, _, _ = approved_case(tmp_path, disposition="approved")
    state._clock.value += timedelta(days=1)
    receipt = expire(state, poll(state)[0][0])
    assert receipt.outcome == "expired"


def test_expiry_holds_no_member_authority_and_rejects_foreign_keys(tmp_path):
    state, approved, _ = approved_case(tmp_path)
    state._clock.value += timedelta(days=1)
    ticket = poll(state)[0][0]
    for context in (
        mutation(key=expiry_operation_key(ticket)),
        system(None, expiry_operation_key(ticket)),
        system(ticket.tenant_id, "decision-expiry:another-operation-key"),
    ):
        with state.write(context) as session:
            with pytest.raises(Forbidden):
                session.workflows.expire_decision(ticket, context)
    context = system("tenant-a", "internal-generic-edit")
    with state.write(context) as session:
        with pytest.raises(Forbidden):
            session.workflows.update(
                approved.case_id,
                UpdateWorkRequest(expected_revision=approved.revision, content=approved.content),
                context,
            )
    with state.read(read()) as session:
        assert session.workflows.get(approved.case_id, read()) == approved


def test_superseded_and_hidden_tickets_write_nothing(tmp_path):
    state, approved, _ = approved_case(tmp_path)
    state._clock.value += timedelta(days=1)
    ticket = poll(state)[0][0]
    content = approved.content.model_copy(deep=True)
    content.note = "A newer revision after the poll"
    newer = save(state, approved, content, key="newer-than-ticket")
    assert expire(state, ticket).outcome == "superseded"
    ctx = mutation(key="restrict-lapsed-case")
    with state.write(ctx) as session:
        session.lifecycle.update(
            approved.case_id,
            LifecycleCommand(
                expected_version=0,
                access="restricted",
                retain_until=None,
                reason="Restricted during isolated review",
            ),
            ctx,
        )
    assert poll(state)[0] == []
    fresh = ticket.model_copy(update={"revision": newer.revision, "work_sha256": newer.sha256})
    assert expire(state, fresh).outcome == "superseded"
    assert events(state, "case.decision.expired") == []


def test_refused_expiry_is_recorded_once_and_retried_against_the_current_head(tmp_path):
    state, _, _ = approved_case(tmp_path)
    state._clock.value += timedelta(days=1)
    ticket = poll(state)[0][0]
    with state._database.connection() as db:
        db.execute("UPDATE identity_principal SET active=0 WHERE principal_id='admin-a'")
    for _ in range(2):
        receipt = expire(state, ticket)
        assert (receipt.outcome, receipt.error_code) == ("blocked", "WORK_OWNER_INVALID")
    blocked = events(state, "case.decision.expiry_blocked")
    assert len(blocked) == 1 and blocked[0]["event"]["metadata"]["code"] == "WORK_OWNER_INVALID"
    assert poll(state)[0] == [ticket]
    with state._database.connection() as db:
        db.execute("UPDATE identity_principal SET active=1 WHERE principal_id='admin-a'")
    assert expire(state, ticket).outcome == "expired"


def test_full_task_list_is_refused_without_partial_revision(tmp_path):
    state, approved, _ = approved_case(tmp_path)
    content = approved.content.model_copy(deep=True)
    content.tasks = [
        WorkTask(task_id=f"isolated-task-{index}", title="Isolated task", owner="admin-a")
        for index in range(100)
    ]
    full = save(state, approved, content, key="fill-task-list")
    assert full.content.decision == approved.content.decision
    state._clock.value += timedelta(days=1)
    receipt = expire(state, poll(state)[0][0])
    assert (receipt.outcome, receipt.error_code) == ("blocked", "WORK_TASK_LIMIT")
    with state.read(read()) as session:
        assert session.workflows.get(approved.case_id, read()) == full


def test_unindexed_heads_are_reported_not_hidden(tmp_path, monkeypatch):
    state = initialized_state(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(ReviewQueueRepository, "project", lambda *_: None)
        create(state, key="unindexed-case")
    assert poll(state) == ([], None, True)


def apply(state, work, rule, key):
    selected = {"priority_rule": rule} if rule else {}
    ctx = mutation(key=f"policy-{key}")
    with state.write(ctx) as session:
        draft = session.policies.create(
            policy_content(name=f"Isolated {key} policy", **selected), ctx
        )
    policy = publish(state, draft, key=f"publish-{key}")
    ctx = mutation(key=f"apply-{key}")
    with state.write(ctx) as session:
        return session.workflows.apply_policy(
            work.case_id,
            ApplyPolicyRequest(
                expected_revision=work.revision,
                policy_id=policy.policy_id,
                policy_revision=policy.revision,
                policy_sha256=policy.sha256,
            ),
            ctx,
        )


def test_queue_applies_each_case_pinned_priority_rule(tmp_path):
    state = initialized_state(tmp_path)
    findings_first = "candidate_findings_then_mandatory_gaps_then_routine/1"
    default = "mandatory_gaps_then_candidate_findings_then_routine/1"
    selected = apply(state, create(state, key="findings-first-case"), findings_first, "first")
    selected = refresh(state, selected, observation(status="matched"), key="refresh-first")
    later = apply(state, create(state, key="default-rule-case"), None, "default")
    later = refresh(state, later, observation(status="matched"), key="refresh-default")
    gap = apply(state, create(state, key="gap-case"), findings_first, "gap")
    with state.read(read()) as session:
        page = session.review_queue.list(QueueFilters(assignment="all"), read())
    ranked = [
        (item.case_id, item.priority_rule, item.priority_tier, item.priority) for item in page.items
    ]
    # The findings-first case leads although both later cases were saved after it; equal
    # tiers under different rules fall back to the newest retained revision.
    assert ranked == [
        (selected.case_id, findings_first, 0, "candidate_findings"),
        (gap.case_id, findings_first, 1, "mandatory_evidence"),
        (later.case_id, default, 1, "candidate_findings"),
    ]
    assert page.default_priority_rule == default
    with state._database.connection() as db:
        stored = {
            row[0]: json.loads(row[1]).get("priority_rule")
            for row in db.execute(
                "SELECT case_id,payload_json FROM review_queue_projection "
                "WHERE revision=(SELECT MAX(revision) FROM review_queue_projection p "
                "WHERE p.case_id=review_queue_projection.case_id)"
            )
        }
    assert stored == {
        selected.case_id: findings_first,
        later.case_id: None,
        gap.case_id: findings_first,
    }
