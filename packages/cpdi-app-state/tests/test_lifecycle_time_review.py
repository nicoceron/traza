"""Whole-second expiry must deny access from the first microsecond onward."""

from datetime import UTC, datetime, timedelta

import pytest
from test_app_state import initialized_state, mutation, read
from test_webhooks import setup
from test_workflows import create

from cpdi_contracts import CaseFilters, CursorPageRequest, NotFound
from cpdi_contracts.lifecycle import LifecycleCommand


def expire(state, case_id):
    deadline = datetime(2026, 8, 28, tzinfo=UTC)
    ctx = mutation(key="exact-retention-boundary")
    with state.write(ctx) as session:
        session.lifecycle.update(
            case_id,
            LifecycleCommand(
                expected_version=0,
                access="active",
                retain_until=deadline,
                reason="Retain only through the agreed deadline",
            ),
            ctx,
        )
    state._clock.value = deadline + timedelta(microseconds=1)


def test_whole_second_retention_denies_case_detail_immediately(tmp_path):
    state = initialized_state(tmp_path)
    work = create(state)
    expire(state, work.case_id)
    with state.read(read()) as session:
        with pytest.raises(NotFound):
            session.cases.get(work.case_id, read())


def test_whole_second_retention_filters_case_and_workflow_lists_immediately(tmp_path):
    state = initialized_state(tmp_path)
    work = create(state)
    expire(state, work.case_id)
    with state.read(read()) as session:
        assert session.cases.list(CaseFilters(), CursorPageRequest(), read()).items == []
        assert session.workflows.list(read()).items == []


def test_whole_second_retention_filters_webhook_receipts_immediately(tmp_path):
    state, _, _, work = setup(tmp_path)
    expire(state, work.case_id)
    with state.read(read()) as session:
        assert session.webhooks.deliveries(read()) == []


@pytest.mark.parametrize("target", ["share", "session"])
def test_whole_second_share_capabilities_expire_immediately(tmp_path, target):
    from test_lifecycle import issued, visitor

    from cpdi_contracts import Unauthorized

    state = initialized_state(tmp_path)
    _, created, _ = issued(state)
    ctx = visitor(created)
    with state.write(ctx) as session:
        _, token, _ = session.lifecycle.exchange(created.token.get_secret_value(), ctx)
    deadline = datetime(2026, 8, 27, 12, 5, tzinfo=UTC)
    table = "lifecycle_report_share" if target == "share" else "lifecycle_share_session"
    with state._database.connection() as db:
        db.execute(f"UPDATE {table} SET expires_at='2026-08-27T12:05:00Z'")  # noqa: S608 - closed fixture table selection
    state._clock.value = deadline + timedelta(microseconds=1)
    with state.read(read()) as session:
        with pytest.raises(Unauthorized):
            session.lifecycle.resolve_shared_session(token)
        if target == "share":
            with pytest.raises(Unauthorized):
                session.lifecycle.resolve_secret(created.token.get_secret_value())


def test_expired_share_sessions_release_bounded_capacity_at_exact_deadline(tmp_path):
    from test_lifecycle import issued, visitor

    state = initialized_state(tmp_path)
    _, created, _ = issued(state)
    with state._database.connection() as db:
        db.executemany(
            "INSERT INTO lifecycle_share_session VALUES(?,?,?,NULL)",
            [
                (f"opaque-test-{number}", created.share.share_id, "2026-08-27T12:05:00Z")
                for number in range(50)
            ],
        )
    state._clock.value = datetime(2026, 8, 27, 12, 5, 0, 1, tzinfo=UTC)
    ctx = visitor(created)
    with state.write(ctx) as session:
        _, token, _ = session.lifecycle.exchange(created.token.get_secret_value(), ctx)
        assert session.lifecycle.resolve_shared_session(token).share_id == created.share.share_id
    with state._database.connection() as db:
        assert db.execute("SELECT count(*) FROM lifecycle_share_session").fetchone()[0] == 1


def test_whole_second_api_credential_expiry_denies_authentication(tmp_path):
    from cpdi_contracts import CreateApiClientRequest, Unauthorized

    state = initialized_state(tmp_path)
    ctx = mutation(key="expiring-client")
    deadline = datetime(2026, 8, 28, tzinfo=UTC)
    with state.write(ctx) as session:
        created = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a",
                display_name="Expiry regression",
                roles=["api_client"],
                expires_at=deadline,
            ),
            ctx,
        )
    state._clock.value = deadline + timedelta(microseconds=1)
    with state.read(read()) as session:
        with pytest.raises(Unauthorized):
            session.principals.resolve_bearer(created.bearer_token)


def test_deadline_key_handles_offsets_microseconds_null_and_malformed_retained_values(tmp_path):
    from cpdi_app_state.sqlite import utc_deadline_key

    state = initialized_state(tmp_path)
    before = "2026-08-27T19:00:00.000001-05:00"
    after = "2026-08-28T00:00:00.000002Z"
    assert utc_deadline_key(before) < utc_deadline_key(after)
    assert utc_deadline_key(None) is None
    assert utc_deadline_key("corrupt") == ""
    with state._database.connection() as db:
        assert (
            db.execute(
                "SELECT cpdi_utc_deadline(?)<cpdi_utc_deadline(?)", (before, after)
            ).fetchone()[0]
            == 1
        )


@pytest.mark.parametrize("value", ["0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00"])
def test_out_of_range_retained_utc_deadline_fails_closed(value, tmp_path):
    from cpdi_app_state.sqlite import utc_deadline_key

    assert utc_deadline_key(value) == ""
    state = initialized_state(tmp_path)
    with state._database.connection() as db:
        assert db.execute("SELECT cpdi_utc_deadline(?)", (value,)).fetchone()[0] == ""


def test_scheduled_watch_creator_expiry_cancels_existing_ticket_immediately(tmp_path):
    from test_repeated_work import work
    from test_scheduled_work import begin, due

    from cpdi_contracts import CreateApiClientRequest
    from cpdi_contracts.repeated_work import WatchContent

    state = initialized_state(tmp_path)
    state.register_internal_service("dagster-callback")
    case = work(state)
    deadline = datetime(2026, 8, 28, tzinfo=UTC)
    ctx = mutation(key="watch-creator-with-expiry")
    with state.write(ctx) as session:
        client = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a",
                display_name="Expiring watch creator",
                roles=["analyst"],
                expires_at=deadline,
            ),
            ctx,
        ).client
    creator = mutation(principal=client.api_client_id, key="watch-before-expiry")
    with state.write(creator) as session:
        session.repeated_work.create_watch(
            WatchContent(
                title="Expiry boundary",
                case_id=case.case_id,
                owner="admin-a",
                policy_version="test-v1",
                interval_hours=1,
                freshness_hours=2,
            ),
            creator,
        )
    ticket = due(state).items[0]
    state._clock.value = deadline + timedelta(microseconds=1)
    result = begin(state, ticket.dispatch_id)
    assert result.state == "cancelled" and result.error_code == "WATCH_AUTHORIZER_REVOKED"
