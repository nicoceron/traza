"""Outbox invariants across durable revisions, restarts, revocation and lease loss."""

from datetime import timedelta

import pytest
from test_app_state import initialized_state, make_state, mutation, read
from test_workflows import create, save

from cpdi_contracts import Conflict, Forbidden, MutationContext, NotFound
from cpdi_contracts.webhooks import CreateWebhook, HookClaim, HookOutcome


def scheduler():
    return MutationContext(
        trace_id="hook-test",
        principal_id="dagster-callback",
        tenant_id=None,
        purpose_code="webhook_dispatch",
        idempotency_key="hook-test-execute",
    )


def setup(tmp_path):
    state = initialized_state(tmp_path)
    state.register_internal_service("dagster-callback")
    work = create(state)
    ctx = mutation(key="hook-create-fixture")
    body = CreateWebhook(
        case_id=work.case_id, endpoint_key="receiver", title="Isolated webhook", acknowledged=True
    )
    with state.write(ctx) as session:
        sub = session.webhooks.create(
            body, "https://receiver.example.com/events", "sealed-fixture", ctx
        )
    content = work.content.model_copy(deep=True)
    content.note = "Isolated revision event"
    updated = save(state, work, content)
    return state, sub, work, updated


def due(state):
    ctx = scheduler()
    with state.write(ctx) as session:
        return session.webhooks.due(ctx)


def claim(state, ticket):
    ctx = scheduler()
    with state.write(ctx) as session:
        return session.webhooks.claim(ticket, ctx)


def complete(state, value, accepted=False):
    ctx = scheduler()
    with state.write(ctx) as session:
        return session.webhooks.complete(
            value,
            HookOutcome(
                accepted=accepted,
                retryable=not accepted,
                http_status=204 if accepted else 503,
                error_code=None if accepted else "WEBHOOK_HTTP_REJECTED",
            ),
            ctx,
        )


def test_revision_transaction_dedupes_and_restart_keeps_message(tmp_path):
    state, sub, _work, updated = setup(tmp_path)
    assert len(due(state).items) == 1
    ctx = mutation(key="update-work-0001")
    with state.write(ctx) as session:
        session.webhooks.enqueue_revision(updated, ctx)
    assert len(due(state).items) == 1
    reopened = make_state(tmp_path)
    reopened._clock.value = state._clock.value
    reopened.initialize()
    first = claim(reopened, due(reopened).items[0])
    assert isinstance(first, HookClaim)
    assert "Isolated revision event" not in first.payload and sub.tenant_id not in first.payload
    assert '"revision":2' in first.payload
    assert due(reopened).items == []
    result = complete(reopened, first, True)
    assert result.state == "delivered" and due(reopened).items == []
    assert complete(reopened, first, True) == result


def test_enqueue_rolls_back_with_caller_transaction(tmp_path):
    state, _, _, updated = setup(tmp_path)
    ctx = mutation(key="rolled-back-hook")
    with pytest.raises(RuntimeError), state.write(ctx) as session:
        from cpdi_contracts.workflows import UpdateWorkRequest

        content = updated.content.model_copy(deep=True)
        content.note = "Must roll back"
        session.workflows.update(
            updated.case_id, UpdateWorkRequest(expected_revision=2, content=content), ctx
        )
        raise RuntimeError("caller rollback")
    assert len(due(state).items) == 1
    with state.read(read()) as session:
        assert session.workflows.get(updated.case_id, read()).revision == 2


def test_retries_exhaust_and_redrive_is_bounded(tmp_path):
    state, _, _, _ = setup(tmp_path)
    identity = None
    for index in range(15):
        ticket = due(state).items[0]
        identity = ticket.delivery_id
        value = claim(state, ticket)
        result = complete(state, value)
        state._clock.value += timedelta(hours=3)
        if (index + 1) % 5 == 0:
            assert result.state == "dead"
            ctx = mutation(key=f"redrive-{index}")
            with state.write(ctx) as session:
                if index == 14:
                    with pytest.raises(Conflict):
                        session.webhooks.redrive(identity, "Receiver was repaired", ctx)
                else:
                    session.webhooks.redrive(identity, "Receiver was repaired", ctx)
    with state.read(read()) as session:
        assert len(session.webhooks.attempts(identity, read())) == 15


def test_last_lost_lease_becomes_dead_without_inventing_delivery(tmp_path):
    state, _, _, _ = setup(tmp_path)
    for _ in range(5):
        value = claim(state, due(state).items[0])
        state._clock.value += timedelta(seconds=61)
    assert due(state).items == []
    with state.read(read()) as session:
        delivery = session.webhooks.delivery(value.delivery_id, read())
        assert delivery.state == "dead" and delivery.delivered_at is None
        assert {a.outcome for a in session.webhooks.attempts(value.delivery_id, read())} == {
            "unknown"
        }


def test_revocation_prevents_claim_and_cross_tenant_visibility(tmp_path):
    state, sub, _, _ = setup(tmp_path)
    ticket = due(state).items[0]
    other = read("tenant-b", "admin-b")
    with state.read(other) as session:
        with pytest.raises(NotFound):
            session.webhooks.subscription(sub.subscription_id, other)
        with pytest.raises(NotFound):
            session.webhooks.delivery(ticket.delivery_id, other)
    ctx = mutation(key="hook-revoke-fixture")
    with state.write(ctx) as session:
        session.webhooks.revoke(sub.subscription_id, "No more deliveries authorized", ctx)
    assert claim(state, ticket).state == "cancelled"
    with state.write(ctx) as session:
        with pytest.raises(Forbidden):
            session.webhooks.due(ctx)


@pytest.mark.parametrize("cause", ["restriction", "retention", "quarantine"])
def test_delivery_read_and_queue_respect_case_visibility(tmp_path, cause):
    from cpdi_contracts.lifecycle import LifecycleCommand

    state, sub, _, work = setup(tmp_path)
    ticket = due(state).items[0]
    ctx = mutation(key="restrict-webhook-case")
    if cause == "quarantine":
        ctx = ctx.model_copy(update={"purpose_code": "case_quarantine"})
        with state.write(ctx) as session:
            session.case_quarantine.set(
                work.case_id,
                ctx,
                expected_version=session.cases.get(work.case_id, ctx).version,
                reason_code="TEST_REVIEW",
                expected_event_id=None,
            )
    else:
        with state.write(ctx) as session:
            session.lifecycle.update(
                work.case_id,
                LifecycleCommand(
                    expected_version=0,
                    access="restricted" if cause == "restriction" else "active",
                    retain_until=state._clock.value - timedelta(days=1)
                    if cause == "retention"
                    else None,
                    reason="Case information access is restricted",
                ),
                ctx,
            )
    with state.read(read()) as session:
        assert session.webhooks.deliveries(read()) == []
        with pytest.raises(NotFound):
            session.webhooks.delivery(ticket.delivery_id, read())
        with pytest.raises(NotFound):
            session.webhooks.attempts(ticket.delivery_id, read())
        # Safe subscription management metadata stays available to revoke authority.
        assert session.webhooks.subscription(sub.subscription_id, read()).case_id == work.case_id
    assert claim(state, ticket).state == "cancelled"


@pytest.mark.parametrize("cause", ["grantor", "tenant", "permission", "revoked"])
def test_authority_loss_after_claim_blocks_send_and_marks_actual_outcome(tmp_path, cause):
    from cpdi_contracts import Unauthorized

    state, sub, _, _ = setup(tmp_path)
    value = claim(state, due(state).items[0])
    if cause == "revoked":
        ctx = mutation(key="revoke-after-claim")
        with state.write(ctx) as session:
            session.webhooks.revoke(sub.subscription_id, "Stop this delivery immediately", ctx)
    else:
        with state._database.connection() as db:
            if cause == "grantor":
                db.execute("UPDATE identity_principal SET active=0 WHERE principal_id='admin-a'")
            elif cause == "permission":
                db.execute(
                    "UPDATE identity_principal SET permissions_json='[]' "
                    "WHERE principal_id='admin-a'"
                )
            else:
                db.execute(
                    "UPDATE identity_tenant SET status='offboarded' WHERE tenant_id='tenant-a'"
                )
    ctx = scheduler()
    with state.write(ctx) as session:
        with pytest.raises((Forbidden, Unauthorized, NotFound)):
            session.webhooks.authorize_claim(value, ctx)
    assert complete(state, value).state == "cancelled"


@pytest.mark.parametrize("corruption", ["payload", "digest", "revision", "claim_endpoint"])
def test_presend_integrity_rejects_corruption(tmp_path, corruption):
    state, _, _, _ = setup(tmp_path)
    value = claim(state, due(state).items[0])
    if corruption == "claim_endpoint":
        value = value.model_copy(update={"endpoint_url": "https://other.example.com/"})
    else:
        with state._database.connection() as db:
            if corruption == "payload":
                db.execute("UPDATE webhook_delivery SET payload='{}'")
            elif corruption == "digest":
                db.execute("UPDATE webhook_delivery SET payload_sha256='broken'")
            else:
                db.execute("UPDATE webhook_delivery SET revision=500")
    ctx = scheduler()
    with state.write(ctx) as session:
        with pytest.raises(Forbidden) as failure:
            session.webhooks.authorize_claim(value, ctx)
        assert failure.value.to_error_detail().code == "WEBHOOK_PAYLOAD_INVALID"


def test_revocation_after_transmission_preserves_http_acceptance(tmp_path):
    state, sub, _, _ = setup(tmp_path)
    value = claim(state, due(state).items[0])
    ctx = mutation(key="revoked-inflight")
    with state.write(ctx) as session:
        session.webhooks.revoke(sub.subscription_id, "Receiver delivery no longer authorized", ctx)
    assert complete(state, value, True).state == "delivered"
    with state.read(read()) as session:
        receipt = session.webhooks.delivery(value.delivery_id, read())
        assert receipt.last_error == "WEBHOOK_REVOKED_AFTER_SEND"
        assert session.webhooks.attempts(value.delivery_id, read())[0].outcome == "accepted"


def test_backpressure_rolls_back_revision_without_silently_dropping_event(tmp_path):
    from cpdi_contracts import ContractViolation

    state, _, _, work = setup(tmp_path)
    with state._database.connection() as db:
        db.execute(
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<999) "
            "INSERT INTO webhook_delivery(delivery_id,subscription_id,tenant_id,case_id,event_id,"
            "revision,payload,payload_sha256,state,next_attempt_at) "
            "SELECT 'delivery_filled_'||n.i,d.subscription_id,d.tenant_id,d.case_id,'event_'||n.i,"
            "d.revision,d.payload,d.payload_sha256,'pending',d.next_attempt_at "
            "FROM n CROSS JOIN (SELECT * FROM webhook_delivery LIMIT 1) d"
        )
    changed = work.content.model_copy(deep=True)
    changed.note = "Rejected revision when receiver is not draining"
    with pytest.raises(ContractViolation) as failure:
        save(state, work, changed, key="backpressure-case-save")
    assert failure.value.to_error_detail().code == "WEBHOOK_BACKPRESSURE"
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read()).revision == work.revision
