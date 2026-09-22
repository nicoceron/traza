"""Scheduling tickets do not let a worker select a tenant or impersonate an admin."""

from datetime import timedelta

import pytest
from test_app_state import initialized_state, make_state, mutation, read
from test_repeated_work import create_watch, result, watch_run, work

from cpdi_contracts import CreateApiClientRequest, Forbidden, MutationContext
from cpdi_contracts.repeated_work import ScheduledDispatchResult, WatchContent


@pytest.fixture
def state(tmp_path):
    value = initialized_state(tmp_path)
    value.register_internal_service("dagster-callback")
    return value


def scheduler():
    return MutationContext(
        trace_id="test-schedule",
        principal_id="dagster-callback",
        tenant_id=None,
        purpose_code="scheduled_watch_dispatch",
        idempotency_key="schedule-test-0001",
    )


def due(state, **kwargs):
    ctx = scheduler()
    with state.write(ctx) as session:
        return session.repeated_work.discover_scheduled(ctx, **kwargs)


def begin(state, dispatch_id, attempt=1, run_id="test-run-one"):
    ctx = scheduler()
    with state.write(ctx) as session:
        return session.repeated_work.begin_scheduled(dispatch_id, attempt, run_id, ctx)


def test_ticket_replay_and_restart_bind_original_owner_and_tenant(state, tmp_path):
    case = work(state)
    watch = create_watch(state, case)
    ticket = due(state).items[0]
    assert due(state).items[0] == ticket
    reopened = make_state(tmp_path)
    reopened.initialize()
    owner_context, watch_id = begin(reopened, ticket.dispatch_id)
    assert owner_context.tenant_id == "tenant-a" and owner_context.principal_id == "admin-a"
    assert watch_id == watch.watch_id
    assert begin(reopened, ticket.dispatch_id).state == "running"
    assert due(reopened).items == []
    reopened._clock.value += timedelta(minutes=6)
    assert due(reopened).items[0].dispatch_id == ticket.dispatch_id
    assert begin(reopened, ticket.dispatch_id, 2, "test-run-two")[1] == watch.watch_id


def test_creator_revocation_stops_watch_even_when_owner_is_active(state):
    case = work(state)
    ctx = mutation(key="create-authorizer-0001")
    with state.write(ctx) as session:
        client = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Isolated watch authorizer", roles=["analyst"]
            ),
            ctx,
        ).client
    creator = mutation(principal=client.api_client_id, key="watch-authored-0001")
    with state.write(creator) as session:
        session.repeated_work.create_watch(
            WatchContent(
                title="Test watch",
                case_id=case.case_id,
                owner="admin-a",
                policy_version="test-v1",
                interval_hours=1,
                freshness_hours=2,
            ),
            creator,
        )
    ticket = due(state).items[0]
    ctx = mutation(key="revoke-authorizer-0001")
    with state.write(ctx) as session:
        session.principals.revoke_api_client(client.api_client_id, ctx)
    result = begin(state, ticket.dispatch_id)
    assert isinstance(result, ScheduledDispatchResult)
    assert result.state == "cancelled" and result.error_code == "WATCH_AUTHORIZER_REVOKED"
    assert due(state).items == []


def test_customer_cannot_poll_or_select_tenant_dispatch(state):
    case = work(state)
    create_watch(state, case)
    ctx = mutation(key="not-scheduler-0001")
    with state.write(ctx) as session:
        with pytest.raises(Forbidden):
            session.repeated_work.discover_scheduled(ctx)
    forged = scheduler().model_copy(update={"tenant_id": "tenant-a"})
    with state.write(forged) as session:
        with pytest.raises(Forbidden):
            session.repeated_work.discover_scheduled(forged)


def test_completion_reconciles_real_refresh_and_does_not_repeat_source_run(state):
    case = work(state)
    watch = create_watch(state, case)
    ticket = due(state).items[0]
    begin(state, ticket.dispatch_id)
    watch_run(state, watch, result(state, case))
    ctx = scheduler()
    with state.write(ctx) as session:
        finished = session.repeated_work.finish_scheduled(
            ticket.dispatch_id, 1, "test-run-one", ctx
        )
    assert finished.state == "completed" and finished.error_code is None
    assert begin(state, ticket.dispatch_id, 2, "late-retry") == finished
    assert due(state).items == []
    with state.read(read()) as session:
        assert len(session.repeated_work.usage(read())["items"]) == 1


def test_scheduled_discovery_is_bounded_and_cursor_reaches_next_watch(state):
    case = work(state)
    for index in range(3):
        ctx = mutation(key=f"watch-bounded-{index}")
        with state.write(ctx) as session:
            session.repeated_work.create_watch(
                WatchContent(
                    title=f"Test watch {index}",
                    case_id=case.case_id,
                    owner="admin-a",
                    policy_version="test-v1",
                    interval_hours=1,
                    freshness_hours=2,
                ),
                ctx,
            )
    first = due(state, limit=2)
    second = due(state, limit=2, cursor=first.next_cursor)
    assert len(first.items) == 2 and len(second.items) == 1 and second.next_cursor is None
    assert not ({x.dispatch_id for x in first.items} & {x.dispatch_id for x in second.items})


def test_source_completion_before_dispatch_crash_is_reconciled_without_new_work(state):
    case = work(state)
    watch = create_watch(state, case)
    ticket = due(state).items[0]
    begin(state, ticket.dispatch_id)
    watch_run(state, watch, result(state, case))
    # Completion of the source result committed, but the dispatch response was lost.
    receipt = begin(state, ticket.dispatch_id, 2, "restarted-run")
    assert receipt.state == "completed"
    assert due(state).items == []


def test_queued_ticket_is_cancelled_when_watch_configuration_changes(state):
    from cpdi_contracts.repeated_work import UpdateWatch

    case = work(state)
    watch = create_watch(state, case)
    ticket = due(state).items[0]
    content = WatchContent.model_validate(watch.model_dump(), extra="ignore")
    content.enabled = False
    ctx = mutation(key="pause-before-dispatch")
    with state.write(ctx) as session:
        paused = session.repeated_work.update_watch(
            watch.watch_id, UpdateWatch(expected_version=watch.version, content=content), ctx
        )
    assert paused.activity == "paused"
    receipt = begin(state, ticket.dispatch_id)
    assert receipt.state == "cancelled" and receipt.error_code == "WATCH_CONFIGURATION_CHANGED"
