"""Accountable review on real immutable work, projections, principals and transactions."""

import sqlite3
from datetime import timedelta

import pytest
from test_app_state import NOW, initialized_state, make_state, mutation, read
from test_identity_mappings import work as identity_work
from test_policies import content as policy_content, create as create_policy, publish
from test_policy_review_regressions import make_reviewer, observation, refresh
from test_workflow_policy import prepared
from test_workflows import save

from cpdi_contracts import Conflict, ContractViolation, Forbidden, NotFound, canonical_json_hash
from cpdi_contracts.policy import ApplyPolicyRequest, UpdatePolicyDraft
from cpdi_contracts.review_escalations import ChangeEscalation, RequestEscalation
from cpdi_contracts.workflows import WorkDecision, WorkTask


def request_body(work, reviewer):
    check = work.content.checks[0]
    return RequestEscalation(
        expected_revision=work.revision,
        expected_sha256=work.sha256,
        check_id=check.check_id,
        check_sha256=canonical_json_hash(check),
        assignee=reviewer,
        due_date=(NOW + timedelta(days=2)).date(),
        reason="Please review this exact isolated finding.",
    )


def request(state, work, reviewer, key="escalation-request"):
    context = mutation(key=key)
    with state.write(context) as session:
        return session.workflows.request_escalation(
            work.case_id, request_body(work, reviewer), context
        )


def change(state, work, action, *, key=None, actor="admin-a", task_id=None, **fields):
    context = mutation(principal=actor, key=key or "escalation-" + action)
    body = ChangeEscalation(
        expected_revision=work.revision,
        expected_sha256=work.sha256,
        action=action,
        reason="Recorded isolated review action.",
        **fields,
    )
    with state.write(context) as session:
        return session.workflows.change_escalation(
            work.case_id, task_id or work.content.tasks[0].task_id, body, context
        )


@pytest.fixture
def escalated(tmp_path):
    state = initialized_state(tmp_path)
    work = identity_work(state)
    policy = publish(state, create_policy(state))
    context = mutation(key="apply-escalation-policy")
    with state.write(context) as session:
        work = session.workflows.apply_policy(
            work.case_id,
            ApplyPolicyRequest(
                expected_revision=work.revision,
                policy_id=policy.policy_id,
                policy_revision=policy.revision,
                policy_sha256=policy.sha256,
            ),
            context,
        )
    reviewer = make_reviewer(state)
    result = request(state, work, reviewer)
    return state, work, result, reviewer, policy


def test_exact_task_receipt_queue_and_restart_replay(escalated, tmp_path):
    state, baseline, work, reviewer, _ = escalated
    task = work.content.tasks[0]
    assert task.status == "open" and task.owner == reviewer
    assert task.escalation.basis.work_sha256 == baseline.sha256
    assert task.escalation.basis.check_sha256 == canonical_json_hash(baseline.content.checks[0])
    assert {ref.evidence_id for ref in task.escalation.basis.evidence} == {
        item.evidence_id for item in baseline.evidence
    }
    assert work.content.checks[0].review == "escalated"
    assert work.content.decision.disposition == "pending"
    later = save(state, work, work.content.model_copy(update={"note": "An unrelated note"}))
    assert later.content.tasks == work.content.tasks
    reopened = make_state(tmp_path)
    reopened.initialize()
    assert request(reopened, baseline, reviewer) == work
    with reopened.read(read()) as session:
        assert session.workflows.get(work.case_id, read(), baseline.revision) == baseline
        assert session.workflows.get(work.case_id, read()) == later
        assert session.audit.verify_chain("tenant-a").status == "pass"
    with state._database.connection() as db:
        # The normal queue projection carries the same actual task owner/deadline.
        row = db.execute(
            "SELECT t.owner_id,t.due_date FROM review_queue_task t "
            "JOIN review_queue_projection p USING(sequence) "
            "WHERE p.case_id=? AND p.revision=? AND t.task_id=?",
            (work.case_id, work.revision, task.task_id),
        ).fetchone()
        assert tuple(row) == (reviewer, task.due_date.isoformat())
        assert (
            db.execute(
                "SELECT COUNT(*) FROM work_operation WHERE case_id=?", (work.case_id,)
            ).fetchone()[0]
            == later.revision
        )


@pytest.mark.parametrize("tamper", ["remove", "complete", "strip", "reassign", "review"])
def test_generic_edit_cannot_remove_or_resolve_managed_task(escalated, tamper):
    state, _, work, _, _ = escalated
    content = work.content.model_copy(deep=True)
    if tamper == "remove":
        content.tasks = []
    elif tamper == "complete":
        content.tasks[0].status = "done"
        content.tasks[0].receipt = "Bypass attempt"
    elif tamper == "strip":
        content.tasks[0].escalation = None
    elif tamper == "reassign":
        content.tasks[0].owner = "admin-a"
    else:
        content.checks[0].review = "accepted"
        content.checks[0].rationale = "Bypass attempt"
    with pytest.raises(ContractViolation, match=r"review task|assigned reviewer"):
        save(state, work, content, "bypass-" + tamper)
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read()) == work


def test_new_unbound_label_is_rejected_and_legacy_task_bytes_remain_absent(tmp_path):
    state, _, _, work, _ = prepared(tmp_path)
    changed = work.content.model_copy(deep=True)
    changed.checks[0].review = "escalated"
    changed.checks[0].rationale = "No assigned review task"
    with pytest.raises(ContractViolation, match="accountable review"):
        save(state, work, changed)
    task = WorkTask(task_id="legacy", title="Unmanaged existing task", owner="admin-a")
    assert task.model_dump(mode="json") == dict(
        task_id="legacy",
        title="Unmanaged existing task",
        owner="admin-a",
        due_date=None,
        status="open",
        receipt="",
        evidence_ids=[],
    )
    assert "escalation" not in task.model_dump_json()


def test_resolver_requires_current_assignee_and_does_not_approve_case(escalated):
    state, _, work, reviewer, _ = escalated
    with pytest.raises(Forbidden, match="assigned reviewer"):
        change(state, work, "resolve", review="needs_information", receipt="test-receipt")
    done = change(
        state, work, "resolve", actor=reviewer, review="needs_information", receipt="test-receipt"
    )
    task = done.content.tasks[0]
    assert task.status == "done" and task.escalation.resolution.actor == reviewer
    assert task.escalation.resolution.reviewed_sha256 == work.sha256
    assert done.content.decision.disposition == "pending"
    assert done.content.checks[0].review == "needs_information"
    assert (
        change(
            state,
            work,
            "resolve",
            actor=reviewer,
            review="needs_information",
            receipt="test-receipt",
        )
        == done
    )
    overridden = done.content.model_copy(deep=True)
    overridden.checks[0].review = "accepted"
    overridden.checks[0].rationale = "An ordinary edit must not replace assigned review"
    with pytest.raises(ContractViolation, match="assigned reviewer"):
        save(state, done, overridden, "override-resolved-review")


def test_new_explicit_review_supersedes_old_task_before_material_reopen(escalated):
    state, _, first, reviewer, _ = escalated
    done = change(
        state,
        first,
        "resolve",
        actor=reviewer,
        review="needs_information",
        receipt="first-resolution",
    )
    another = make_reviewer_again(state)
    second = request(state, done, another, "explicit-second-review")
    old, latest = second.content.tasks
    assert old.status == "done" and old.escalation.superseded_by == latest.task_id
    second_done = change(
        state,
        second,
        "resolve",
        actor=another,
        key="second-resolution",
        task_id=latest.task_id,
        review="needs_information",
        receipt="second-retained-resolution",
    )
    changed = refresh(state, second_done)
    assert changed.content.tasks[0] == old
    assert changed.content.tasks[1].status == "open"
    assert changed.content.tasks[1].escalation.material_changed
    assert len([task for task in changed.content.tasks if task.status == "open"]) == 1
    with state.read(read()) as session:
        assert session.workflows.get(done.case_id, read(), done.revision) == done


def test_revoked_reviewer_does_not_deadlock_cancellation_or_reassignment(escalated):
    state, _, work, reviewer, _ = escalated
    context = mutation(key="revoke-escalated-reviewer")
    with state.write(context) as session:
        session.principals.revoke_api_client(reviewer, context)
    another = make_reviewer_again(state)
    reassigned = change(state, work, "reassign", assignee=another, due_date=NOW.date())
    assert reassigned.content.tasks[0].owner == another
    cancelled = change(state, reassigned, "cancel")
    assert cancelled.content.tasks[0].status == "cancelled"
    assert cancelled.content.tasks[0].escalation.basis == work.content.tasks[0].escalation.basis


def make_reviewer_again(state):
    from cpdi_contracts import CreateApiClientRequest

    context = mutation(key="second-reviewer")
    with state.write(context) as session:
        return session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Second isolated reviewer", roles=["reviewer"]
            ),
            context,
        ).client.api_client_id


def test_revoked_assignee_who_also_owns_case_uses_normal_owner_reassignment(tmp_path):
    state, _, _, work, _ = prepared(tmp_path)
    reviewer = make_reviewer(state)
    owned = save(state, work, work.content.model_copy(update={"owner": reviewer}))
    assigned = request(state, owned, reviewer)
    context = mutation(key="revoke-case-owner-reviewer")
    with state.write(context) as session:
        session.principals.revoke_api_client(reviewer, context)
    with pytest.raises(ContractViolation, match="active workspace member"):
        change(state, assigned, "cancel")
    # Existing case-owner authority handles an invalid owner; escalation does not bypass it.
    recovered = save(
        state,
        assigned,
        assigned.content.model_copy(update={"owner": "admin-a"}),
        "recover-case-owner",
    )
    assert recovered.content.tasks == assigned.content.tasks
    cancelled = change(state, recovered, "cancel")
    assert cancelled.content.tasks[0].status == "cancelled"


def test_legacy_unmanaged_escalated_label_is_readable_and_only_unchanged_edits_pass(tmp_path):
    from cpdi_app_state.workflow_escalations import guard_generic_update
    from cpdi_contracts.workflows import WorkRevision

    _, _, _, work, _ = prepared(tmp_path)
    raw = work.model_dump(mode="json", exclude={"sha256"})
    raw["content"]["checks"][0]["review"] = "escalated"
    raw["content"]["checks"][0]["rationale"] = "Historical unassigned escalation"
    legacy = WorkRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
    assert legacy.model_dump(mode="json") == {**raw, "sha256": canonical_json_hash(raw)}
    notes = legacy.content.model_copy(update={"note": "An unrelated note"})
    guard_generic_update(legacy, notes)
    altered = notes.model_copy(deep=True)
    altered.checks[0].rationale = "A new unbound escalated claim"
    with pytest.raises(ContractViolation, match="accountable review"):
        guard_generic_update(legacy, altered)


@pytest.mark.parametrize("producer", ["screening", "scope", "policy", "directory"])
def test_every_material_producer_reopens_and_preserves_old_binding(escalated, producer):
    state, _, work, reviewer, policy = escalated
    done = change(
        state,
        work,
        "resolve",
        actor=reviewer,
        review="needs_information",
        receipt="resolved-before-change",
    )
    if producer == "screening":
        changed = refresh(state, done)
    elif producer == "scope":
        content = done.content.model_copy(deep=True)
        content.scope.relationship = "A different relationship"
        changed = save(state, done, content)
    elif producer == "policy":
        context = mutation(key="new-policy-for-escalation")
        with state.write(context) as session:
            draft = session.policies.draft(
                policy.policy_id,
                UpdatePolicyDraft(
                    expected_revision=policy.revision,
                    content=policy_content(change_reason="Changed reviewed policy"),
                ),
                context,
            )
        newer = publish(state, draft, key="publish-escalation-policy")
        context = mutation(key="replace-escalation-policy")
        with state.write(context) as session:
            changed = session.workflows.apply_policy(
                done.case_id,
                ApplyPolicyRequest(
                    expected_revision=done.revision,
                    policy_id=newer.policy_id,
                    policy_revision=newer.revision,
                    policy_sha256=newer.sha256,
                ),
                context,
            )
    else:
        from cpdi_contracts.workflows import RefreshWorkRequest

        evidence = done.evidence[0].model_copy(deep=True)
        evidence.payload["name"] = "Changed source subject"
        evidence.source_revision = "subject-r2"
        evidence.payload["revision_id"] = "subject-r2"
        evidence.payload["source_revision_ids"] = ["subject-r2"]
        evidence.sha256 = canonical_json_hash(evidence.payload)
        context = mutation(key="replace-escalation-directory")
        with state.write(context) as session:
            changed = session.workflow_directory.capture_directory(
                done.case_id,
                RefreshWorkRequest(expected_revision=done.revision),
                [evidence],
                context,
            )
    task = changed.content.tasks[0]
    assert task.status == "open" and task.escalation.material_changed
    assert task.escalation.basis == work.content.tasks[0].escalation.basis
    assert task.escalation.resolution == done.content.tasks[0].escalation.resolution
    assert changed.content.checks[0].review == "unreviewed"
    with pytest.raises(Conflict, match="changed scope"):
        change(
            state,
            changed,
            "resolve",
            key="stale-resolution",
            actor=reviewer,
            review="needs_information",
            receipt="cannot-resolve-old",
        )
    rebased = change(state, changed, "rebase")
    assert rebased.content.tasks[0].escalation.basis.work_sha256 == changed.sha256
    assert not rebased.content.tasks[0].escalation.material_changed
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read(), work.revision) == work


def test_old_basis_removed_by_policy_requires_explicit_cancel(escalated):
    state, _, work, _, policy = escalated
    content = policy_content(change_reason="Replace the policy check")
    content.checks[0].source_id = "UN_SECURITY_COUNCIL"
    content.checks[0].check_id = "source-UN_SECURITY_COUNCIL"
    context = mutation(key="replace-policy-check")
    with state.write(context) as session:
        draft = session.policies.draft(
            policy.policy_id,
            UpdatePolicyDraft(expected_revision=policy.revision, content=content),
            context,
        )
    newer = publish(state, draft, key="publish-replaced-check")
    context = mutation(key="apply-replaced-check")
    with state.write(context) as session:
        changed = session.workflows.apply_policy(
            work.case_id,
            ApplyPolicyRequest(
                expected_revision=work.revision,
                policy_id=newer.policy_id,
                policy_revision=newer.revision,
                policy_sha256=newer.sha256,
            ),
            context,
        )
    assert changed.content.tasks[0].escalation.material_changed
    with pytest.raises(ContractViolation, match="retained relationship"):
        change(state, changed, "rebase")
    cancelled = change(state, changed, "cancel")
    assert cancelled.content.tasks[0].status == "cancelled"


def test_note_on_stale_task_preserves_existing_information_decision(escalated):
    state, _, work, _, _ = escalated
    changed = refresh(state, work, observation())
    content = changed.content.model_copy(deep=True)
    content.decision = WorkDecision(
        disposition="needs_information", rationale="Awaiting the new evidence review"
    )
    waiting = save(state, changed, content)
    note = save(
        state,
        waiting,
        waiting.content.model_copy(update={"note": "Unrelated customer note"}),
        "note-after-waiting",
    )
    assert note.content.decision == waiting.content.decision
    assert note.content.tasks == waiting.content.tasks


def test_private_list_refresh_reopens_exact_version_bound_review(tmp_path):
    from test_private_lists import NAME, NIT, case_with_list_policy, create_list, edit, run_lists

    state = initialized_state(tmp_path)
    head = create_list(state)
    first = edit(state, head, "first-escalated-list-entry", identifier=NIT, primary_name=NAME)
    baseline = run_lists(
        state, case_with_list_policy(state, first.list), "first-escalated-list-check"
    )
    reviewer = make_reviewer(state)
    assigned = request(state, baseline, reviewer)
    done = change(
        state,
        assigned,
        "resolve",
        actor=reviewer,
        review="needs_information",
        receipt="reviewed-private-list-version-one",
    )
    prior_ref = next(item for item in baseline.evidence if item.kind == "private_list")
    assert prior_ref.evidence_id in {
        item.evidence_id for item in assigned.content.tasks[0].escalation.basis.evidence
    }
    edit(state, first.list, "next-escalated-list-version", primary_name="Another isolated entry")
    updated = run_lists(state, done, "next-escalated-list-check")
    assert updated.content.tasks[0].status == "open"
    assert updated.content.tasks[0].escalation.material_changed
    assert updated.content.tasks[0].escalation.basis == assigned.content.tasks[0].escalation.basis
    assert (
        updated.content.tasks[0].escalation.resolution
        == done.content.tasks[0].escalation.resolution
    )
    with state.read(read()) as session:
        historical = session.workflows.get(baseline.case_id, read(), baseline.revision)
        assert (
            next(item for item in historical.evidence if item.kind == "private_list") == prior_ref
        )


def test_exact_version_actor_tenant_and_atomic_failure(escalated):
    state, baseline, work, reviewer, _ = escalated
    with pytest.raises(Conflict):
        request(state, baseline, reviewer, key="fresh-stale-command")
    foreign = mutation("tenant-b", "admin-b", "foreign-review-command")
    with state.write(foreign) as session:
        with pytest.raises((NotFound, Forbidden)):
            session.workflows.request_escalation(
                work.case_id, request_body(work, reviewer), foreign
            )
    with state._database.connection() as db:
        db.execute(
            "CREATE TRIGGER fail_escalation_audit BEFORE INSERT ON audit_audit_event "
            "WHEN json_extract(NEW.payload_json,'$.event.event_type')="
            "'case.review.escalation.cancel' "
            "BEGIN SELECT RAISE(ABORT,'isolated atomic failure'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        change(state, work, "cancel")
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read()) == work
        assert session.audit.verify_chain("tenant-a").status == "pass"
