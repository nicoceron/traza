"""Real SQLite all-or-nothing assignment, including failures caught by the caller."""

# ruff: noqa: S608 -- SQL interpolation is limited to isolated fixture table names.
import sqlite3
from datetime import timedelta

import pytest
from test_app_state import initialized_state, mutation, read
from test_workflows import create, save

from cpdi_contracts import (
    Conflict,
    ContractViolation,
    CreateApiClientRequest,
    Forbidden,
    NotFound,
    Unauthorized,
    canonical_json_hash,
)
from cpdi_contracts.case_assignment import (
    AssignmentInput,
    ConfirmAssignment,
    assignment_request_hash,
)
from cpdi_contracts.workflows import WorkDecision, WorkTask


@pytest.fixture
def assignment(tmp_path):
    state = initialized_state(tmp_path)
    ctx = mutation(key="assignment-target")
    with state.write(ctx) as session:
        member = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a",
                display_name="Isolated assignee",
                roles=["analyst"],
                expires_at=state._clock.value + timedelta(hours=2),
            ),
            ctx,
        ).client
    works = [create(state, key=f"assignment-case-{i}") for i in range(2)]
    content = works[0].content.model_copy(deep=True)
    content.tasks = [WorkTask(task_id="existing-task", title="Existing task", owner="admin-a")]
    content.decision = WorkDecision(disposition="needs_information", rationale="Existing decision")
    works[0] = save(state, works[0], content)
    body = AssignmentInput(
        target_owner=member.api_client_id,
        items=[
            dict(case_id=work.case_id, revision=work.revision, sha256=work.sha256) for work in works
        ],
    )
    with state.read(read()) as session:
        preview = session.case_assignments.preview(body, read())
    return state, works, ConfirmAssignment(**body.model_dump(), preview_sha256=preview.sha256)


def execute(state, body, key="assign-confirmed", actor="admin-a"):
    ctx = mutation(key=key, principal=actor)
    with state.write(ctx) as session:
        return session.case_assignments.assign(body, ctx)


def saved(state, works):
    with state.read(read()) as session:
        return [session.workflows.get(work.case_id, read()) for work in works]


def test_exact_selection_preserves_tasks_decision_and_replays_after_later_head(assignment):
    state, works, body = assignment
    receipt = execute(state, body)
    assert receipt.sha256 == canonical_json_hash(
        receipt.model_dump(mode="json", exclude={"sha256"})
    )
    updated = saved(state, works)
    for before, after, item in zip(works, updated, receipt.items, strict=True):
        expected = before.content.model_copy(update={"owner": body.target_owner})
        assert after.content == expected and after.evidence == before.evidence
        assert after.decision_by == before.decision_by and after.decision_at == before.decision_at
        assert item.sha256 == after.sha256 and item.revision == before.revision + 1
    newer = updated[0].content.model_copy(update={"note": "Later authorized edit"})
    save(state, updated[0], newer, "later-case-edit")
    assert execute(state, body) == receipt
    with state.read(read()) as session:
        assert (
            session.case_assignments.operation(
                "assign-confirmed", assignment_request_hash(body), read()
            )
            == receipt
        )
    with pytest.raises(Conflict):
        execute(state, body.model_copy(update={"target_owner": "admin-a"}))
    with pytest.raises(Conflict):
        execute(state, body, actor=body.target_owner)


@pytest.mark.parametrize("change", ["case", "revoked", "expired", "permissions"])
def test_changed_case_or_member_never_partially_assigns(assignment, change):
    state, works, body = assignment
    if change == "case":
        works[1] = save(
            state,
            works[1],
            works[1].content.model_copy(update={"note": "Concurrent"}),
            "concurrent-change",
        )
    elif change == "revoked":
        ctx = mutation(key="revoke-member")
        with state.write(ctx) as session:
            session.principals.revoke_api_client(body.target_owner, ctx)
    elif change == "expired":
        state._clock.value += timedelta(hours=3)
    else:
        with state._database.connection() as db:
            db.execute(
                "UPDATE identity_principal SET roles_json='[]',permissions_json='[\"case:read\"]' "
                "WHERE principal_id=?",
                (body.target_owner,),
            )
    with pytest.raises((Conflict, ContractViolation, Forbidden)):
        execute(state, body)
    assert saved(state, works) == works
    with state._database.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM case_owner_assignment").fetchone()[0] == 0


def test_one_unauthorized_case_and_foreign_tenant_reject_the_entire_set(assignment):
    from cpdi_contracts.lifecycle import LifecycleCommand

    state, works, body = assignment
    ctx = mutation(key="restrict-one-case")
    with state.write(ctx) as session:
        session.lifecycle.update(
            works[1].case_id,
            LifecycleCommand(
                access="restricted",
                expected_version=0,
                retain_until=None,
                reason="Isolated access restriction",
            ),
            ctx,
        )
    with pytest.raises((NotFound, Forbidden)):
        execute(state, body)
    with state.read(read()) as session:
        assert session.workflows.get(works[0].case_id, read()) == works[0]
    foreign = mutation(tenant="tenant-b", principal="admin-b", key="foreign-assignment")
    with state.write(foreign) as session, pytest.raises((NotFound, Forbidden, ContractViolation)):
        session.case_assignments.assign(body, foreign)


@pytest.mark.parametrize("failure", ["append", "audit"])
def test_failure_rolls_back_all_workflows_receipts_projections_and_audit(assignment, failure):
    state, works, body = assignment
    table = "work_revision" if failure == "append" else "audit_audit_event"
    condition = (
        f"NEW.case_id='{works[1].case_id}'"
        if failure == "append"
        else "json_extract(NEW.payload_json,'$.event.event_type')='case.owner_bulk_assigned'"
    )
    with state._database.connection() as db:
        before = {
            name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
            for name in (
                "work_revision",
                "work_operation",
                "audit_audit_event",
                "case_owner_assignment",
            )
        }
        db.execute(
            f"CREATE TRIGGER assignment_test_failure BEFORE INSERT ON {table} "
            f"WHEN {condition} BEGIN SELECT RAISE(ABORT,'assignment injected'); END"
        )
    ctx = mutation(key="atomic-assignment")
    with state.write(ctx) as session:
        with pytest.raises(sqlite3.IntegrityError, match="assignment injected"):
            session.case_assignments.assign(body, ctx)
    assert saved(state, works) == works
    with state._database.connection() as db:
        assert before == {
            name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in before
        }
        db.execute("DROP TRIGGER assignment_test_failure")
    assert len(execute(state, body, "atomic-assignment").items) == 2


def test_membership_change_requires_a_new_preview_even_when_still_authorized(assignment):
    state, works, body = assignment
    with state._database.connection() as db:
        db.execute(
            "UPDATE identity_principal SET roles_json='[\"workspace_admin\"]' WHERE principal_id=?",
            (body.target_owner,),
        )
    with pytest.raises(Conflict) as failure:
        execute(state, body)
    assert failure.value.to_error_detail().code == "ASSIGNMENT_PREVIEW_CHANGED"
    assert saved(state, works) == works


def test_concurrent_confirmations_only_commit_one_revision_set(assignment):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    state, works, body = assignment
    barrier = Barrier(2)

    def run(key):
        barrier.wait()
        try:
            return execute(state, body, key)
        except Conflict as failure:
            return failure.to_error_detail().code

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(run, ["simultaneous-first", "simultaneous-second"]))
    assert results.count("ASSIGNMENT_CASE_CHANGED") == 1
    assert [work.revision for work in saved(state, works)] == [work.revision + 1 for work in works]
    with state._database.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM case_owner_assignment").fetchone()[0] == 1


def test_receipt_is_immutable_actor_bound_and_fails_closed_on_corruption(assignment):
    from cpdi_contracts import IntegrityFailure

    state, _works, body = assignment
    execute(state, body)
    with state._database.connection() as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE case_owner_assignment SET payload_sha256=?", ("a" * 64,))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM case_owner_assignment")
        # Simulate damaged storage beneath the immutable command API.
        name = db.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' "
            "AND tbl_name='case_owner_assignment' AND sql LIKE '%UPDATE%'"
        ).fetchone()[0]
        db.execute(f"DROP TRIGGER {name}")
        db.execute("UPDATE case_owner_assignment SET payload_sha256=?", ("a" * 64,))
    with state.read(read()) as session, pytest.raises(IntegrityFailure):
        session.case_assignments.operation(
            "assign-confirmed", assignment_request_hash(body), read()
        )


def test_replay_requires_current_actor_and_case_access(assignment):
    state, _works, body = assignment
    execute(state, body)
    with state._database.connection() as db:
        db.execute("UPDATE identity_principal SET active=0 WHERE principal_id='admin-a'")
    with pytest.raises(Unauthorized) as failure:
        execute(state, body)
    assert failure.value.to_error_detail().code in {
        "UNAUTHORIZED",
        "ASSIGNMENT_MEMBER_UNAVAILABLE",
        "AUTHORIZATION_DENIED",
    }


def test_plain_case_and_query_wide_inputs_are_explicitly_unsupported(assignment):
    from pydantic import ValidationError

    from cpdi_contracts import CreateCaseRequest

    state, _works, body = assignment
    ctx = mutation(key="plain-case-assignment-test")
    with state.write(ctx) as session:
        case = session.cases.create(
            CreateCaseRequest(title="Plain isolated case", purpose_code="test"), ctx
        )
    plain = AssignmentInput(
        target_owner=body.target_owner,
        items=[dict(case_id=case.case_id, revision=1, sha256="a" * 64)],
    )
    with state.read(read()) as session, pytest.raises(ContractViolation) as failure:
        session.case_assignments.preview(plain, read())
    assert failure.value.to_error_detail().code == "ASSIGNMENT_WORKFLOW_REQUIRED"
    for rows in [
        [],
        body.items * 2,
        [dict(case_id=f"case-{i:03}", revision=1, sha256="a" * 64) for i in range(51)],
    ]:
        with pytest.raises(ValidationError):
            AssignmentInput(target_owner=body.target_owner, items=rows)
    with pytest.raises(ValidationError):
        AssignmentInput.model_validate(
            dict(target_owner=body.target_owner, query="all matching", items=body.items)
        )
