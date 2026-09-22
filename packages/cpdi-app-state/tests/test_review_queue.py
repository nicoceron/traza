"""Full-library priority, snapshot paging and exact-attention acknowledgements."""

from datetime import UTC, datetime, timedelta

import pytest
from test_app_state import initialized_state, mutation, read
from test_workflows import create, save

from cpdi_contracts import Conflict, ContractViolation, DependencyUnavailable
from cpdi_contracts.review_queue import AcknowledgeReview, QueueFilters
from cpdi_contracts.workflows import WorkTask


def queue(state, **filters):
    with state.read(read()) as session:
        return session.review_queue.list(QueueFilters(**filters), read())


def test_queue_visibility_assignment_complete_paging_and_scope_binding(tmp_path):
    state = initialized_state(tmp_path)
    expected = []
    for number in range(55):
        expected.append(create(state, key=f"queue-case-{number:03d}").case_id)
    seen, cursor = [], None
    with state.read(read()) as session:
        while True:
            page = session.review_queue.list(QueueFilters(), read(), limit=7, cursor=cursor)
            seen.extend(item.case_id for item in page.items)
            cursor = page.next_cursor
            if cursor is None:
                break
        assert len(seen) == len(set(seen)) == 55 and set(seen) == set(expected)
        first = session.review_queue.list(QueueFilters(), read(), limit=2)
        with pytest.raises(ContractViolation, match="cursor"):
            session.review_queue.list(
                QueueFilters(query="different"), read(), cursor=first.next_cursor
            )
    with state.read(read("tenant-b", "admin-b")) as session:
        assert (
            session.review_queue.list(
                QueueFilters(assignment="all"), read("tenant-b", "admin-b")
            ).items
            == []
        )


def test_ack_is_revision_bound_and_new_work_reappears(tmp_path):
    state = initialized_state(tmp_path)
    work = create(state)
    item = queue(state).items[0]
    request = AcknowledgeReview(
        expected_revision=item.revision,
        work_sha256=item.work_sha256,
        attention_sha256=item.attention_sha256,
        reason="Reviewed attention; awaiting supplier evidence",
    )
    ctx = mutation(key="acknowledge-review")
    with state.write(ctx) as session:
        saved = session.review_queue.acknowledge(work.case_id, request, ctx)
        assert session.review_queue.acknowledge(work.case_id, request, ctx) == saved
    assert queue(state).items == []
    assert queue(state, acknowledged="only").items[0].acknowledged
    changed = work.content.model_copy(deep=True)
    changed.note = "New retained case revision"
    newer = save(state, work, changed)
    assert queue(state).items[0].revision == newer.revision
    ctx = mutation(key="stale-attention-ack")
    with state.write(ctx) as session:
        with pytest.raises(Conflict):
            session.review_queue.acknowledge(work.case_id, request, ctx)


def test_snapshot_does_not_skip_updated_cases_and_lifecycle_still_hides(tmp_path):
    state = initialized_state(tmp_path)
    first = create(state, key="snapshot-first")
    second = create(state, key="snapshot-second")
    with state.read(read()) as session:
        page = session.review_queue.list(QueueFilters(), read(), limit=1)
    assert page.items[0].case_id == second.case_id
    changed = first.content.model_copy(deep=True)
    changed.note = "Updated after first page"
    save(state, first, changed)
    with state.read(read()) as session:
        tail = session.review_queue.list(QueueFilters(), read(), limit=1, cursor=page.next_cursor)
        assert tail.items[0].case_id == first.case_id and tail.items[0].revision == 1
    from cpdi_contracts.lifecycle import LifecycleCommand

    ctx = mutation(key="hide-queued-case")
    with state.write(ctx) as session:
        session.lifecycle.update(
            first.case_id,
            LifecycleCommand(
                expected_version=0,
                access="restricted",
                retain_until=None,
                reason="Restricted during evidence review",
            ),
            ctx,
        )
    with state.read(read()) as session:
        assert (
            session.review_queue.list(
                QueueFilters(), read(), limit=1, cursor=page.next_cursor
            ).items
            == []
        )


def test_task_deadline_invalidates_prior_ack_without_revision_change(tmp_path):
    state = initialized_state(tmp_path)
    work = create(state)
    content = work.content.model_copy(deep=True)
    content.tasks = [
        WorkTask(
            task_id="followup",
            title="Request source evidence",
            owner="admin-a",
            due_date=datetime(2026, 8, 27, tzinfo=UTC).date(),
        )
    ]
    saved = save(state, work, content)
    item = queue(state).items[0]
    ctx = mutation(key="ack-task-before-due")
    with state.write(ctx) as session:
        session.review_queue.acknowledge(
            work.case_id,
            AcknowledgeReview(
                expected_revision=saved.revision,
                work_sha256=item.work_sha256,
                attention_sha256=item.attention_sha256,
                reason="Waiting for assigned source collection",
            ),
            ctx,
        )
    state._clock.value += timedelta(days=1)
    item = queue(state, overdue=True, assignment="assigned").items[0]
    assert item.overdue_tasks == 1 and not item.acknowledged and item.revision == saved.revision


def test_priority_is_global_not_recent_first_sample(tmp_path):
    from test_workflows import evidence

    from cpdi_contracts.workflows import CreateWorkRequest, WorkContent, WorkScope

    state = initialized_state(tmp_path)
    missing = create(state, key="old-mandatory-gap")
    for number in range(55):
        ctx = mutation(key=f"routine-work-{number:03d}")
        with state.write(ctx) as session:
            session.workflows.create(
                CreateWorkRequest(
                    kind="market",
                    title=f"Recent routine {number}",
                    content=WorkContent(
                        owner="admin-a",
                        scope=WorkScope(
                            question="Review market",
                            geography="National",
                            as_of=datetime(2026, 8, 27, tzinfo=UTC).date(),
                        ),
                    ),
                ),
                [evidence()],
                ctx,
            )
    with state.read(read()) as session:
        page = session.review_queue.list(QueueFilters(assignment="all"), read(), limit=1)
        assert (
            page.items[0].case_id == missing.case_id
            and page.items[0].priority == "mandatory_evidence"
        )
        assert session.review_queue.list(
            QueueFilters(kind="market", freshness="current"), read(), limit=50
        ).next_cursor


def test_legacy_backfill_is_bounded_verified_and_no_partial_queue(tmp_path, monkeypatch):
    from cpdi_app_state.review_queue import ReviewQueueRepository

    state = initialized_state(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(ReviewQueueRepository, "project", lambda *_: None)
        first = create(state, key="legacy-unindexed-one")
        create(state, key="legacy-unindexed-two")
    with pytest.raises(DependencyUnavailable):
        queue(state)
    ctx = mutation(tenant=None, principal="report-callback", key="trusted-backfill-one")
    with state.write(ctx) as session:
        result = session.review_queue.backfill(ctx, limit=1)
        assert result.processed == 1 and result.remaining
    with pytest.raises(DependencyUnavailable):
        queue(state)
    ctx = mutation(tenant=None, principal="report-callback", key="trusted-backfill-two")
    with state.write(ctx) as session:
        result = session.review_queue.backfill(ctx, limit=1)
        assert result.processed == 1 and not result.remaining
    assert first.case_id in {item.case_id for item in queue(state).items}
