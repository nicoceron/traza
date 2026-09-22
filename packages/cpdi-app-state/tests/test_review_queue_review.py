"""Independent queue boundary regressions; isolated application databases only."""

from datetime import date

import pytest
from test_app_state import initialized_state, mutation, read
from test_workflows import create, save

from cpdi_contracts import ContractViolation, Forbidden
from cpdi_contracts.review_queue import QueueFilters
from cpdi_contracts.workflows import ReviewCheck


def test_tenant_bound_wildcard_principal_cannot_backfill_other_tenants(tmp_path, monkeypatch):
    from cpdi_app_state.review_queue import ReviewQueueRepository

    state = initialized_state(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(ReviewQueueRepository, "project", lambda *_: None)
        create(state)
    ctx = mutation(tenant="tenant-b", principal="admin-b", key="tenant-global-backfill")
    with state.write(ctx) as session:
        with pytest.raises(Forbidden):
            session.review_queue.backfill(ctx, limit=1)


def test_maximum_check_date_does_not_crash_projection_and_rolls_back_cleanly(tmp_path):
    state = initialized_state(tmp_path)
    work = create(state)
    content = work.content.model_copy(deep=True)
    # Customer-supplied dates must be explicitly rejected or handled without overflow.
    try:
        content.checks = [
            ReviewCheck(check_id="manual", label="Customer check", valid_until=date.max)
        ]
        saved = save(state, work, content)
        with state.read(read()) as session:
            item = session.review_queue.list(QueueFilters(), read()).items[0]
            assert item.revision == saved.revision
    except (ValueError, ContractViolation):
        with state.read(read()) as session:
            assert session.workflows.get(work.case_id, read()).revision == work.revision


def test_check_day_is_inclusive_and_expiry_reopens_acknowledged_attention(tmp_path):
    from datetime import UTC, datetime

    from test_workflows import body

    from cpdi_contracts.review_queue import AcknowledgeReview
    from cpdi_contracts.workflows import WorkDecision, approval_gaps

    state = initialized_state(tmp_path)
    work = create(state, request=body(kind="shortlist"))
    content = work.content.model_copy(deep=True)
    content.checks = [
        ReviewCheck(
            check_id="manual",
            label="Retained observation",
            execution="succeeded",
            identity="corroborated",
            outcome="candidate_finding",
            review="accepted",
            evidence_ids=["source-one"],
            receipt="Independent review receipt",
            rationale="Relevant retained observation reviewed",
            valid_until=date(2026, 8, 27),
        )
    ]
    content.decision = WorkDecision(
        disposition="declined",
        rationale="Decision retained for deadline review",
        expires_on=date(2026, 8, 28),
    )
    work = save(state, work, content)
    with state.read(read()) as session:
        item = session.review_queue.list(QueueFilters(), read()).items[0]
        assert item.missing_required == item.stale_required == 0
        assert not item.decision_expired
    assert "manual" not in approval_gaps(content, date(2026, 8, 27))
    ctx = mutation(key="ack-current-source")
    with state.write(ctx) as session:
        session.review_queue.acknowledge(
            work.case_id,
            AcknowledgeReview(
                expected_revision=work.revision,
                work_sha256=work.sha256,
                attention_sha256=item.attention_sha256,
                reason="Observation reviewed before validity deadline",
            ),
            ctx,
        )
    state._clock.value = datetime(2026, 8, 28, tzinfo=UTC)
    with state.read(read()) as session:
        stale = session.review_queue.list(QueueFilters(freshness="stale"), read()).items[0]
        assert stale.stale_required == 1 and stale.decision_expired and not stale.acknowledged
        assert stale.attention_sha256 != item.attention_sha256
    assert "manual" in approval_gaps(content, date(2026, 8, 28))


def test_replayed_acknowledgement_cannot_bypass_new_case_restriction(tmp_path):
    from cpdi_contracts import NotFound
    from cpdi_contracts.lifecycle import LifecycleCommand
    from cpdi_contracts.review_queue import AcknowledgeReview

    state = initialized_state(tmp_path)
    work = create(state)
    with state.read(read()) as session:
        item = session.review_queue.list(QueueFilters(), read()).items[0]
    body = AcknowledgeReview(
        expected_revision=item.revision,
        work_sha256=item.work_sha256,
        attention_sha256=item.attention_sha256,
        reason="Acknowledged the current evidence gap",
    )
    ctx = mutation(key="ack-before-restriction")
    with state.write(ctx) as session:
        session.review_queue.acknowledge(work.case_id, body, ctx)
    restriction = mutation(key="restrict-after-ack")
    with state.write(restriction) as session:
        session.lifecycle.update(
            work.case_id,
            LifecycleCommand(
                expected_version=0,
                access="restricted",
                retain_until=None,
                reason="Restrict review information immediately",
            ),
            restriction,
        )
    with state.write(ctx) as session:
        with pytest.raises(NotFound):
            session.review_queue.acknowledge(work.case_id, body, ctx)
    with state.read(read()) as session:
        assert session.review_queue.list(QueueFilters(acknowledged="only"), read()).items == []
