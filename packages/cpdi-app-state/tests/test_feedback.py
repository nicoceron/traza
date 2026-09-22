"""Isolated feedback persistence, authorization and immutable evidence tests."""

import sqlite3

import pytest
from test_app_state import initialized_state, make_state, mutation, read
from test_workflows import create

from cpdi_contracts import (
    Conflict,
    CreateApiClientRequest,
    Forbidden,
    NotFound,
    canonical_json_hash,
)
from cpdi_contracts.feedback import SubmitFeedback, TriageFeedback


def body(work, **updates):
    item = work.evidence[0]
    return SubmitFeedback(
        case_id=work.case_id,
        case_revision=work.revision,
        case_sha256=work.sha256,
        evidence_id=item.evidence_id,
        evidence_sha256=item.sha256,
        category="wrong_subject",
        explanation="Isolated source identity disagreement",
        expected_behavior="Keep both observations pending independent review",
        **updates,
    )


def submit(state, request, key="feedback-submit-one", principal="admin-a"):
    context = mutation(key=key, principal=principal)
    with state.write(context) as session:
        return session.feedback.submit(request, context)


def test_restart_replay_triage_history_preserves_original_evidence(tmp_path):
    state = initialized_state(tmp_path)
    work = create(state)
    request = body(work)
    first = submit(state, request)
    assert submit(state, request) == first
    update = TriageFeedback(
        expected_revision=1,
        status="resolved",
        rationale="Reviewed issue; separate identity adjudication still required",
    )
    ctx = mutation(key="feedback-triage-one")
    with state.write(ctx) as session:
        resolved = session.feedback.triage(first.feedback_id, update, ctx)
        assert resolved.previous_sha256 == first.sha256
        assert session.workflows.get(work.case_id, ctx) == work
    state = make_state(tmp_path)
    state.initialize()
    with state.write(ctx) as session:
        assert session.feedback.triage(first.feedback_id, update, ctx) == resolved
    with state.read(read()) as session:
        assert session.feedback.get(first.feedback_id, read()) == resolved
        assert session.feedback.history(first.feedback_id, read()).items == [resolved, first]
        assert session.feedback.list(work.case_id, read()).items == [resolved]
        assert (
            session.feedback.operation(
                "feedback-submit-one",
                canonical_json_hash({"action": "submit", "body": request.model_dump(mode="json")}),
                read(),
            )
            == first
        )
        assert session.workflows.get(work.case_id, read()) == work
        assert session.audit.verify_chain("tenant-a").status == "pass"
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM product_feedback_revision")


def test_exact_scope_and_conflicting_retry_fail_without_partial_writes(tmp_path):
    state = initialized_state(tmp_path)
    work = create(state)
    request = body(work)
    first = submit(state, request)
    for field in ("case_sha256", "evidence_sha256"):
        with pytest.raises(Conflict):
            submit(state, request.model_copy(update={field: "0" * 64}), key=field)
    with pytest.raises(Conflict):
        submit(state, request.model_copy(update={"explanation": "Conflicting new intention"}))
    ctx = mutation(key="stale-triage-one")
    with state.write(ctx) as session:
        with pytest.raises(Conflict):
            session.feedback.triage(
                first.feedback_id,
                TriageFeedback(
                    expected_revision=2, status="declined", rationale="Stale review must fail"
                ),
                ctx,
            )
        assert session.feedback.get(first.feedback_id, ctx) == first
    with state.read(read("tenant-b", "admin-b")) as session:
        with pytest.raises(NotFound):
            session.feedback.get(first.feedback_id, read("tenant-b", "admin-b"))
        with pytest.raises(NotFound):
            session.feedback.list(work.case_id, read("tenant-b", "admin-b"))


def test_viewer_cannot_submit_analyst_cannot_triage_or_recover_another_actor(tmp_path):
    state = initialized_state(tmp_path)
    work = create(state)
    ctx = mutation(key="create-test-identities")
    with state.write(ctx) as session:
        viewer = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Test viewer", roles=["viewer"]
            ),
            ctx,
        )
        analyst = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Test analyst", roles=["analyst"]
            ),
            ctx,
        )
    with pytest.raises(Forbidden):
        submit(state, body(work), principal=viewer.client.api_client_id)
    first = submit(state, body(work), principal=analyst.client.api_client_id)
    ctx = mutation(key="analyst-triage-one", principal=analyst.client.api_client_id)
    with state.write(ctx) as session:
        with pytest.raises(Forbidden):
            session.feedback.triage(
                first.feedback_id,
                TriageFeedback(
                    expected_revision=1, status="resolved", rationale="Unauthorized review"
                ),
                ctx,
            )
    with state.read(read()) as session:
        with pytest.raises(Conflict):
            session.feedback.operation(
                "feedback-submit-one",
                canonical_json_hash(
                    {"action": "submit", "body": body(work).model_dump(mode="json")}
                ),
                read(),
            )


def test_bounded_cursor_and_case_restriction(tmp_path):
    from cpdi_contracts.lifecycle import LifecycleCommand

    state = initialized_state(tmp_path)
    work = create(state)
    values = [submit(state, body(work), key=f"feedback-item-{index}") for index in range(3)]
    with state.read(read()) as session:
        page = session.feedback.list(work.case_id, read(), limit=2)
        next_page = session.feedback.list(work.case_id, read(), limit=2, after=page.next_cursor)
        assert {item.feedback_id for item in page.items + next_page.items} == {
            item.feedback_id for item in values
        }
        assert next_page.next_cursor is None
    ctx = mutation(key="restrict-feedback-case")
    with state.write(ctx) as session:
        session.lifecycle.update(
            work.case_id,
            LifecycleCommand(
                expected_version=0,
                access="restricted",
                retain_until=None,
                reason="Isolated restriction",
            ),
            ctx,
        )
    with state.read(read()) as session:
        with pytest.raises(NotFound):
            session.feedback.get(values[0].feedback_id, read())
