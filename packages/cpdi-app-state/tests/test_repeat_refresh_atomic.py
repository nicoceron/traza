"""Real P05 leases bind one combined revision, comparison and usage transaction."""

import sqlite3
from datetime import timedelta

import pytest
from test_app_state import initialized_state, mutation, read
from test_private_lists import NAME, NIT, SUBJECT, case_with_list_policy, create_list, edit, uses

from cpdi_contracts import (
    Conflict,
    CreateApiClientRequest,
    Forbidden,
    NotFound,
    Unauthorized,
    canonical_json_hash,
)
from cpdi_contracts.private_lists import ChangePrivateList
from cpdi_contracts.repeated_work import (
    BatchInput,
    BatchRow,
    ConfirmBatch,
    ExecuteBatch,
    UpdateWatch,
    WatchContent,
)


@pytest.fixture
def setup(tmp_path):
    state = initialized_state(tmp_path)
    head = create_list(state)
    changed = edit(state, head, "initial-entry", identifier=NIT, primary_name=NAME)
    work = case_with_list_policy(state, changed.list)
    ctx = mutation(key="watch-create")
    with state.write(ctx) as session:
        watch = session.repeated_work.create_watch(
            WatchContent(
                title="Isolated private-list watch",
                case_id=work.case_id,
                owner="admin-a",
                policy_version=work.content.scope.policy_version,
                interval_hours=1,
                freshness_hours=24,
            ),
            ctx,
        )
    return state, changed.list, work, watch


def claim(setup, key="watch-run"):
    state, _, _, watch = setup
    ctx = mutation(key=key)
    with state.write(ctx) as session:
        return session.repeated_work.claim_watch(watch.watch_id, ctx), ctx


def complete(state, claimed, ctx):
    with state.write(ctx) as session:
        return session.repeated_work.complete_refresh(
            claimed,
            [],
            {
                "candidate_id": SUBJECT,
                "name": NAME,
                "nit_base": NIT,
            },
            ctx,
        )


def retained(state, case):
    with state.read(read()) as session:
        return session.workflows.get(case.case_id, read()), session.usage.summary(read())


def test_private_only_atomic_refresh_has_one_revision_one_usage_and_no_public_checks(setup):
    state, _, work, _ = setup
    claimed, ctx = claim(setup)
    finished = complete(state, claimed, ctx)
    saved, usage = retained(state, work)
    assert saved.revision == work.revision + 1
    assert finished.last_success <= saved.updated_at and finished.last_error is None
    assert len([item for item in saved.evidence if item.kind == "private_list"]) == 1
    assert not any(item.kind == "screening" for item in saved.evidence)
    assert usage.totals.units == 1 and usage.totals.known_source_calls == 0
    assert usage.by_workflow[0].key == "watch_refresh"
    with pytest.raises(Conflict):
        complete(state, claimed, ctx)
    assert retained(state, work)[0] == saved
    assert retained(state, work)[1].totals == usage.totals


def test_expired_lease_cannot_append_any_revision_or_charge(setup):
    state, _, work, _ = setup
    claimed, ctx = claim(setup)
    state._clock.value += timedelta(minutes=6)
    with pytest.raises(Conflict, match="expired"):
        complete(state, claimed, ctx)
    saved, usage = retained(state, work)
    assert saved == work and usage.totals.units == 0
    replacement, ctx2 = claim(setup, "retry-expired")
    assert replacement.operation_key == claimed.operation_key
    complete(state, replacement, ctx2)
    _, usage = retained(state, work)
    assert usage.totals.interrupted == 1 and usage.totals.units == 1


def test_watch_update_cancels_lease_without_late_workflow_write(setup):
    state, _, work, original = setup
    claimed, ctx = claim(setup)
    update = mutation(key="watch-disable")
    with state.write(update) as session:
        watch = session.repeated_work.watch(original.watch_id, update)
        content = WatchContent.model_validate(
            watch.model_dump(include=set(WatchContent.model_fields))
        )
        content.enabled = False
        session.repeated_work.update_watch(
            watch.watch_id, UpdateWatch(expected_version=watch.version, content=content), update
        )
    with pytest.raises(Conflict):
        complete(state, claimed, ctx)
    saved, usage = retained(state, work)
    assert saved == work and usage.totals.cancelled == 1 and usage.totals.units == 0


def test_usage_failure_rolls_back_revision_projections_receipt_and_watch_completion(setup):
    state, _, work, watch = setup
    claimed, ctx = claim(setup)
    with state._database.connection() as db:
        db.execute(
            "CREATE TRIGGER reject_repeat_charge BEFORE INSERT ON usage_attempt "
            "WHEN NEW.outcome='completed' BEGIN SELECT RAISE(ABORT,'isolated failure'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="isolated failure"):
        complete(state, claimed, ctx)
    saved, usage = retained(state, work)
    assert saved == work and usage.totals.attempts == 0
    with state._database.connection() as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM private_list_case_use WHERE case_id=?", (work.case_id,)
            ).fetchone()[0]
            == 0
        )
        assert (
            db.execute(
                "SELECT COUNT(*) FROM work_operation WHERE key_hash=?",
                (canonical_json_hash(claimed.operation_key + ":policy-refresh-v1"),),
            ).fetchone()[0]
            == 0
        )
        assert db.execute("SELECT COUNT(*) FROM repeat_usage").fetchone()[0] == 0
        db.execute("DROP TRIGGER reject_repeat_charge")
    assert complete(state, claimed, ctx).watch_id == watch.watch_id
    assert retained(state, work)[1].totals.units == 1


def test_list_head_is_read_inside_final_transaction(setup):
    state, head, work, _ = setup
    claimed, ctx = claim(setup)
    with state.read(ctx) as session:
        assert session.repeated_work.refresh_input(claimed, ctx)[0] == work
    newer = edit(
        state, head, "new-entry", identifier="900123457", primary_name="Other isolated company"
    )
    complete(state, claimed, ctx)
    saved, _ = retained(state, work)
    match = next(item for item in saved.evidence if item.kind == "private_list")
    assert match.payload["list"]["version"] == newer.list.content_version
    assert match.payload["list"]["manifest_sha256"] == newer.list.manifest_sha256


def test_batch_finalization_checks_admitted_version_before_any_append(setup):
    state, _, work, _ = setup
    ctx = mutation(key="batch-create")
    with state.write(ctx) as session:
        preview = session.repeated_work.preview_batch(
            BatchInput(
                title="Isolated",
                policy_version=work.content.scope.policy_version,
                rows=[BatchRow(row_id="one", case_id=work.case_id)],
            ),
            ctx,
        )
        assert preview.maximum_source_calls == 0
        batch = session.repeated_work.create_batch(
            ConfirmBatch(input=preview.input, preview_sha256=preview.preview_sha256), ctx
        )
    ctx = mutation(key="batch-execute")
    with state.write(ctx) as session:
        session.repeated_work.begin_batch_execution(
            batch.batch_id, ExecuteBatch(expected_version=batch.version, max_items=1), ctx
        )
        claimed = session.repeated_work.claim_execution_item(batch.batch_id, ctx)
    cancel = mutation(key="batch-cancel")
    with state.write(cancel) as session:
        current = session.repeated_work.batch(batch.batch_id, cancel)
        session.repeated_work.command_batch(batch.batch_id, "cancel", current.version, cancel)
    with pytest.raises(Conflict):
        complete(state, claimed, ctx)
    saved, usage = retained(state, work)
    assert saved == work and usage.totals.cancelled == 1 and usage.totals.units == 0


def advance(setup):
    setup[0]._clock.value += timedelta(hours=1, seconds=1)
    return claim(setup, "next-watch-run")


def changes(state):
    with state.read(read()) as session:
        return session.repeated_work.changes(read())["items"]


def test_complete_current_list_versions_allow_actual_removal_comparison(setup):
    state, head, work, _ = setup
    first, ctx = claim(setup)
    complete(state, first, ctx)
    captured = retained(state, work)[0]
    candidate = next(e for e in captured.evidence if e.kind == "private_list").payload[
        "candidates"
    ][0]
    edit(state, head, "remove-entry", remove=candidate["entry_id"])
    second, ctx = advance(setup)
    complete(state, second, ctx)
    events = changes(state)
    assert len(events) == 1 and events[0].removed
    assert all(collection.complete for collection in events[0].after.collections)
    assert retained(state, work)[1].totals.units == 2


@pytest.mark.parametrize("reason", ["retired", "retention", "expired_entry"])
def test_unavailable_or_expired_scope_never_infers_removal_or_charges(setup, reason):
    state, head, work, _ = setup
    if reason == "expired_entry":
        with state.read(read()) as session:
            from cpdi_contracts.private_lists import EntrySearch

            entry = session.private_lists.search(head.list_id, EntrySearch(), read()).items[0]
        head = edit(
            state,
            head,
            "validity-entry",
            entry_id=entry.entry_id,
            identifier=NIT,
            primary_name=NAME,
            valid_until=state._clock.value.date().isoformat(),
        ).list
    first, ctx = claim(setup)
    complete(state, first, ctx)
    if reason == "retired":
        ctx = mutation(key="retire-list")
        with state.write(ctx) as session:
            session.private_lists.change(
                head.list_id,
                ChangePrivateList(
                    expected_revision=head.revision, action="retire", reason="Isolated retirement"
                ),
                ctx,
            )
    else:
        state._clock.value += timedelta(days=600 if reason == "retention" else 1)
    second, ctx = advance(setup)
    finished = complete(state, second, ctx)
    saved, usage = retained(state, work)
    assert finished.last_error == "SOURCE_INCOMPLETE"
    assert not any(event.removed for event in changes(state))
    assert usage.totals.units == (0 if reason == "retention" else 1)
    assert usage.totals.partial == 1
    assert saved.revision == work.revision + 2
    with state._database.connection() as db:
        import json

        baseline = json.loads(db.execute("SELECT observation_json FROM repeat_watch").fetchone()[0])
        assert baseline["case_revision"] == work.revision + 1


@pytest.mark.parametrize("reason", ["revoked", "expired"])
def test_current_list_owner_access_controls_matching_and_readiness(setup, reason):
    state, head, work, _ = setup
    ctx = mutation(key="list-owner-client")
    with state.write(ctx) as session:
        owner = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a",
                display_name="Isolated list owner",
                roles=["analyst"],
                expires_at=state._clock.value + timedelta(hours=2),
            ),
            ctx,
        ).client
        metadata = head.metadata.model_copy(update={"owner_id": owner.api_client_id})
    ctx = mutation(key="list-owner-transfer")
    with state.write(ctx) as session:
        session.private_lists.change(
            head.list_id,
            ChangePrivateList(
                expected_revision=head.revision,
                action="update",
                metadata=metadata,
                reason="Isolated owner transfer",
            ),
            ctx,
        )
    first, ctx = claim(setup)
    complete(state, first, ctx)
    captured = retained(state, work)[0]
    if reason == "revoked":
        ctx = mutation(key="revoke-list-owner")
        with state.write(ctx) as session:
            session.principals.revoke_api_client(owner.api_client_id, ctx)
    else:
        state._clock.value += timedelta(hours=3)
    assert uses(state, captured)[0].state == "owner_unavailable"
    second, ctx = advance(setup)
    assert complete(state, second, ctx).last_error == "SOURCE_INCOMPLETE"
    saved, usage = retained(state, work)
    match = next(e for e in saved.evidence if e.kind == "private_list")
    assert match.payload["status"] == "unavailable" and match.payload["candidates"] == []
    assert usage.totals.units == 1 and usage.totals.partial == 1
    assert not any(event.removed for event in changes(state))


def test_claim_cannot_be_completed_from_another_tenant_or_actor(setup):
    state, _, work, _ = setup
    claimed, ctx = claim(setup)
    other = mutation(tenant="tenant-b", principal="admin-b", key="foreign-lease")
    with pytest.raises((Forbidden, NotFound)):
        complete(state, claimed, other)
    # The live reservation belongs to its original principal even in the same tenant.
    create = mutation(key="other-client-create")
    with state.write(create) as session:
        actor = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Other isolated actor", roles=["analyst"]
            ),
            create,
        ).client
    other = mutation(principal=actor.api_client_id, key="other-actor-lease")
    with pytest.raises((Forbidden, Conflict)):
        complete(state, claimed, other)
    assert retained(state, work)[0] == work
    complete(state, claimed, ctx)
    assert retained(state, work)[1].totals.units == 1


def test_scheduled_creator_revocation_after_claim_prevents_any_evidence_commit(setup):
    from test_scheduled_work import begin, due

    state, _, work, _ = setup
    state.register_internal_service("dagster-callback")
    ctx = mutation(key="scheduled-creator-client")
    with state.write(ctx) as session:
        creator = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Isolated watch creator", roles=["analyst"]
            ),
            ctx,
        ).client
    ctx = mutation(principal=creator.api_client_id, key="scheduled-watch-create")
    with state.write(ctx) as session:
        watch = session.repeated_work.create_watch(
            WatchContent(
                title="Creator authorized private watch",
                case_id=work.case_id,
                owner="admin-a",
                policy_version=work.content.scope.policy_version,
                interval_hours=1,
                freshness_hours=24,
            ),
            ctx,
        )
    dispatches = [begin(state, ticket.dispatch_id) for ticket in due(state).items]
    execution, watch_id = next(pair for pair in dispatches if pair[1] == watch.watch_id)
    with state.write(execution) as session:
        claimed = session.repeated_work.claim_watch(watch_id, execution)
    ctx = mutation(key="scheduled-creator-revoke")
    with state.write(ctx) as session:
        session.principals.revoke_api_client(creator.api_client_id, ctx)
    with pytest.raises((Forbidden, Unauthorized)):
        complete(state, claimed, execution)
    saved, usage = retained(state, work)
    assert saved == work and usage.totals.units == 0


def test_pinned_case_revision_change_during_collection_aborts_combined_write(setup):
    from cpdi_contracts.workflows import UpdateWorkRequest

    state, _, work, _ = setup
    claimed, ctx = claim(setup)
    update = mutation(key="concurrent-case-update")
    with state.write(update) as session:
        newer = session.workflows.update(
            work.case_id,
            UpdateWorkRequest(
                expected_revision=work.revision,
                content=work.content,
            ),
            update,
        )
    with pytest.raises(Conflict, match="changed during refresh"):
        complete(state, claimed, ctx)
    assert retained(state, work)[0] == newer
    assert retained(state, work)[1].totals.units == 0
