"""Real SQLite execution owners: pagination, current authority and exact destinations."""

import sqlite3
from datetime import timedelta

import pytest
from test_app_state import initialized_state, make_state, mutation, read
from test_investigations import approve, start
from test_repeated_work import batch, create_watch, work
from test_scheduled_work import begin, due
from test_workflows import save

from cpdi_contracts import ContractViolation, NotFound
from cpdi_contracts.investigations import RunCommand
from cpdi_contracts.lifecycle import LifecycleCommand
from cpdi_contracts.repeated_work import UpdateWatch, WatchContent
from cpdi_contracts.unfinished_work import RunFilters
from cpdi_contracts.workflows import IssueWorkReport, WorkDecision


def page(state, *, kind=None, limit=5, cursor=None, context=None):
    context = context or read()
    with state.read(context) as session:
        return session.unfinished_work.list(
            RunFilters(kind=kind), context, limit=limit, cursor=cursor
        )


def pending_report(state, case):
    content = case.content.model_copy(deep=True)
    content.decision = WorkDecision(
        disposition="needs_information", rationale="Isolated pending review"
    )
    reviewed = save(state, case, content)
    ctx = mutation(key="unfinished-report")
    with state.write(ctx) as session:
        return reviewed, session.workflows.request_report(
            case.case_id, IssueWorkReport(expected_revision=reviewed.revision), ctx
        )


def populated(state):
    investigation = approve(state)
    run = start(state, investigation)
    case = work(state)
    queued = batch(state, [case])
    watch = create_watch(state, case)
    state.register_internal_service("dagster-callback")
    dispatch = due(state).items[0]
    reviewed, report = pending_report(state, case)
    return run, queued, watch, dispatch, reviewed, report


def test_four_real_owners_order_filter_restart_and_no_writes(tmp_path):
    state = initialized_state(tmp_path)
    run, queued, _watch, dispatch, reviewed, report = populated(state)
    before = (tmp_path / "app.sqlite").read_bytes()
    first = page(state, limit=2)
    assert [x.kind for x in first.items] == ["case_report", "watch"]
    second = page(state, limit=2, cursor=first.next_cursor)
    assert [x.kind for x in second.items] == ["batch", "investigation"]
    assert second.next_cursor is None
    assert [x.resource_id for x in first.items + second.items] == [
        report.report_id,
        dispatch.dispatch_id,
        queued.batch_id,
        run.run_id,
    ]
    assert first.items[0].revision == reviewed.revision
    assert first.items[0].work_sha256 == reviewed.sha256
    assert first.items[1].updated_at is None
    assert second.items[0].owner_id is None
    assert second.items[0].owner_basis == "not_recorded"
    assert page(state, kind="investigation", limit=1).items[0].resource_id == run.run_id
    assert page(state, context=read("tenant-b", "admin-b")).items == []
    assert (tmp_path / "app.sqlite").read_bytes() == before
    reopened = make_state(tmp_path)
    reopened._clock.value = state._clock.value
    assert page(reopened).items == page(state).items


@pytest.mark.parametrize("offset", [0, -5])
def test_cursor_high_waters_exclude_backdated_and_same_time_new_work(tmp_path, offset):
    state = initialized_state(tmp_path)
    for i in range(4):
        start(state, approve(state, key=f"test-plan-{i}"), key=f"test-run-{i}")
    first = page(state, limit=1)
    original = {x.resource_id for x in page(state).items}
    time = state._clock.value
    retained_created = first.items[0].created_at
    original_clock = state._clock.now_utc
    state._clock.now_utc = lambda: retained_created + timedelta(seconds=offset)
    new = start(state, approve(state, key="backdated-plan"), key="backdated-run")
    state._clock.now_utc = original_clock
    state._clock.value = time
    cursor, seen = first.next_cursor, {first.items[0].resource_id}
    while cursor:
        following = page(state, limit=1, cursor=cursor)
        seen.update(x.resource_id for x in following.items)
        cursor = following.next_cursor
    assert seen == original and new.run_id not in seen
    assert new.run_id in {x.resource_id for x in page(state).items}
    with pytest.raises(ContractViolation):
        page(state, kind="investigation", cursor=first.next_cursor)
    with pytest.raises(ContractViolation):
        page(state, cursor=first.next_cursor, context=read("tenant-b", "admin-b"))


def test_every_batch_member_is_filtered_before_limit_and_retention_is_current(tmp_path):
    state = initialized_state(tmp_path)
    one = work(state)
    hidden = work(state, "hidden-case")
    investigation = start(state, approve(state))
    batch(state, [one, hidden])
    ctx = mutation(key="restrict-later-member")
    with state.write(ctx) as session:
        session.lifecycle.update(
            hidden.case_id,
            LifecycleCommand(
                expected_version=0,
                access="restricted",
                retain_until=None,
                reason="Isolated visibility boundary",
            ),
            ctx,
        )
    result = page(state, limit=1)
    assert [x.resource_id for x in result.items] == [investigation.run_id]
    assert result.next_cursor is None


def test_current_completed_state_removes_rows_without_replacing_page_snapshot(tmp_path):
    state = initialized_state(tmp_path)
    older = start(state, approve(state, key="older-plan"), key="older-run")
    start(state, approve(state, key="newer-plan"), key="newer-run")
    first = page(state, limit=1)
    ctx = mutation(key="cancel-old")
    with state.write(ctx) as session:
        session.investigations.cancel(
            older.run_id, RunCommand(expected_control_version=older.control_version), ctx
        )
    assert page(state, cursor=first.next_cursor).items == []


def test_cursor_rechecks_current_permissions_and_actor(tmp_path):
    state = initialized_state(tmp_path)
    populated(state)
    first = page(state, limit=1)
    # Exercise retained principal permissions: normal policy resolves them on each read.
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        db.execute(
            "UPDATE identity_principal SET permissions_json=? WHERE principal_id=?",
            ('["case:read"]', "admin-a"),
        )
    with pytest.raises(ContractViolation):
        page(state, cursor=first.next_cursor)
    assert "investigation" not in page(state).readable_kinds


def test_exact_occurrence_survives_terminal_state_and_checks_watch_case_tenant(tmp_path):
    state = initialized_state(tmp_path)
    _, _, watch, dispatch, case, _ = populated(state)
    ctx = mutation(key="disable-watch")
    content = WatchContent.model_validate(watch.model_dump(), extra="ignore")
    content.enabled = False
    with state.write(ctx) as session:
        session.repeated_work.update_watch(
            watch.watch_id, UpdateWatch(expected_version=watch.version, content=content), ctx
        )
    assert begin(state, dispatch.dispatch_id).state == "cancelled"
    with state.read(read()) as session:
        detail = session.repeated_work.scheduled_occurrence(
            dispatch.dispatch_id, read(), watch_id=watch.watch_id
        )
        assert detail.state == "cancelled" and not detail.configuration_current
        assert detail.case_id == case.case_id and detail.completed_at
        with pytest.raises(NotFound):
            session.repeated_work.scheduled_occurrence(
                dispatch.dispatch_id, read(), watch_id="another-watch"
            )
    other = read("tenant-b", "admin-b")
    with state.read(other) as session, pytest.raises(NotFound):
        session.repeated_work.scheduled_occurrence(dispatch.dispatch_id, other)


def test_exact_report_rechecks_original_revision_and_case_after_new_head(tmp_path):
    state = initialized_state(tmp_path)
    case, report = pending_report(state, work(state))
    content = case.content.model_copy(deep=True)
    content.note = "Newer head is not the retained report input"
    save(state, case, content, key="newer-work-head")
    with state.read(read()) as session:
        result = session.workflows.report(case.case_id, report.report_id, read())
        assert result.revision == case.revision and result.work_sha256 == case.sha256
        with pytest.raises(NotFound):
            session.workflows.report("other-case", report.report_id, read())
    ctx = mutation(key="hide-report-case")
    with state.write(ctx) as session:
        session.lifecycle.update(
            case.case_id,
            LifecycleCommand(
                expected_version=0,
                access="restricted",
                retain_until=None,
                reason="Isolated visibility",
            ),
            ctx,
        )
    assert page(state).items == []
    with state.read(read()) as session, pytest.raises(NotFound):
        session.workflows.report(case.case_id, report.report_id, read())
