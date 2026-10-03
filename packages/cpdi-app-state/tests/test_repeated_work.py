"""Private queue restart, cancellation, source completeness and exact usage tests."""

from datetime import timedelta

import pytest
from test_app_state import initialized_state, make_state, mutation, read
from test_workflows import body, evidence, save

from cpdi_contracts import Conflict, ContractViolation, NotFound, canonical_json_hash
from cpdi_contracts.repeated_work import (
    BatchInput,
    BatchRow,
    ChangeCommand,
    ConfirmBatch,
    ExecuteBatch,
    PortfolioContent,
    PortfolioMember,
    RefreshResult,
    SnapshotCollection,
    UpdatePortfolio,
    WatchContent,
    compare_observations,
)


@pytest.fixture
def state(tmp_path):
    return initialized_state(tmp_path)


def work(state, key="repeat-case-0001"):
    request = body()
    request.content.scope.policy_name = "Test policy"
    request.content.scope.policy_version = "test-v1"
    ctx = mutation(key=key)
    with state.write(ctx) as session:
        return session.workflows.create(request, [evidence()], ctx)


def preview(state, cases):
    request = BatchInput(
        title="Explicit authorized cases",
        policy_version="test-v1",
        rows=[BatchRow(row_id=str(i + 1), case_id=case.case_id) for i, case in enumerate(cases)],
    )
    with state.read(read()) as session:
        return session.repeated_work.preview_batch(request, read())


def batch(state, cases):
    planned = preview(state, cases)
    request = ConfirmBatch(input=planned.input, preview_sha256=planned.preview_sha256)
    ctx = mutation(key="create-batch-0001")
    with state.write(ctx) as session:
        return session.repeated_work.create_batch(request, ctx)


def test_csv_confirmation_binds_raw_file_and_mapping_to_the_source_preview(state):
    from cpdi_contracts.repeated_work import BatchFile

    subject = work(state)
    request = BatchInput(
        title="Isolated file intake",
        policy_version="test-v1",
        rows=[BatchRow(row_id="2", case_id=subject.case_id)],
        import_file=BatchFile(
            csv_text=f"case_id,nota\n{subject.case_id},original\n", case_id_column=0
        ),
    )
    with state.read(read()) as session:
        planned = session.repeated_work.preview_batch(request, read())
    changed = request.model_copy(deep=True)
    changed.import_file.csv_text = changed.import_file.csv_text.replace("original", "changed")
    context = mutation(key="file-preview-changed")
    with state.write(context) as session, pytest.raises(Conflict) as failure:
        session.repeated_work.create_batch(
            ConfirmBatch(input=changed, preview_sha256=planned.preview_sha256), context
        )
    assert failure.value.to_error_detail().code == "BATCH_PREVIEW_CHANGED"
    context = mutation(key="file-preview-confirmed")
    with state.write(context) as session:
        saved = session.repeated_work.create_batch(
            ConfirmBatch(input=request, preview_sha256=planned.preview_sha256), context
        )
    assert saved.items[0].row_id == "2" and saved.items[0].case_id == subject.case_id
    assert "csv_text" not in saved.model_dump_json() and "original" not in saved.model_dump_json()


def test_execution_does_not_replace_a_stale_selected_row_with_an_unconfirmed_row(state):
    one, two = work(state), work(state, "repeat-case-0002")
    value = batch(state, [one, two])
    context = mutation(key="bounded-stale-row")
    request = ExecuteBatch(expected_version=value.version, max_items=1)
    with state.write(context) as session:
        execution = session.repeated_work.begin_batch_execution(value.batch_id, request, context)
    assert execution.row_ids == ["1"]
    content = one.content.model_copy(deep=True)
    content.scope.question = "Changed after admission"
    save(state, one, content)
    with state.write(context) as session:
        stopped = session.repeated_work.claim_execution_item(value.batch_id, context)
    assert stopped.items[0].state == "failed"
    assert stopped.items[0].error_code == "CASE_REVISION_CHANGED"
    assert stopped.items[1].state == "pending" and stopped.items[1].attempts == 0
    with state.write(context) as session:
        assert (
            session.repeated_work.begin_batch_execution(value.batch_id, request, context) == stopped
        )
    digest = canonical_json_hash(
        {
            "action": "batch.execute",
            "body": {"id": value.batch_id, **request.model_dump(mode="json")},
        }
    )
    with state.read(read()) as session:
        assert session.repeated_work.operation(context.idempotency_key, digest, read()) == stopped
        assert session.repeated_work.usage(read())["items"] == []


def claim(state, value):
    ctx = mutation(key="claim-batch-0001")
    with state.write(ctx) as session:
        return session.repeated_work.claim_item(value.batch_id, ctx)


def result(state, case, *, records=None, complete=True, accepted=True, shared_reuse=False):
    return RefreshResult(
        case_id=case.case_id,
        case_revision=case.revision,
        observed_at=state._clock.now_utc(),
        policy_version="test-v1",
        collections=[
            SnapshotCollection(
                source_identity="test-source",
                comparison_key="test-source:subject-one:v1",
                revision="test-r1",
                accepted=accepted,
                complete=complete,
                records=records if records is not None else {"native-a": canonical_json_hash("a")},
            )
        ],
        shared_reuse=shared_reuse,
        source_calls=0 if shared_reuse else 1,
    )


def finish(state, lease, value):
    ctx = mutation(key="complete-batch-0001")
    with state.write(ctx) as session:
        return session.repeated_work.complete_item(lease, value, None, ctx)


def test_private_portfolio_owner_atomicity_and_restart(state, tmp_path):
    case = work(state)
    body = PortfolioContent(
        title="Private supplier portfolio",
        owner="admin-a",
        members=[
            PortfolioMember(
                case_id=case.case_id,
                owner="admin-a",
                relationship="Supplier",
                tags=["Needs evidence"],
            )
        ],
    )
    ctx = mutation(key="create-portfolio-0001")
    with state.write(ctx) as session:
        value = session.repeated_work.create_portfolio(body, ctx)
    with state.write(ctx) as session:
        assert session.repeated_work.create_portfolio(body, ctx) == value
    reopened = make_state(tmp_path)
    reopened.initialize()
    with reopened.read(read()) as session:
        assert session.repeated_work.portfolio(value.portfolio_id, read()) == value
    other = read("tenant-b", "admin-b")
    with state.read(other) as session:
        with pytest.raises(NotFound):
            session.repeated_work.portfolio(value.portfolio_id, other)
    body.members[0].owner = "admin-b"
    bad = mutation(key="bad-portfolio-0001")
    with state.write(bad) as session:
        with pytest.raises(ContractViolation):
            session.repeated_work.update_portfolio(
                value.portfolio_id, UpdatePortfolio(expected_version=1, content=body), bad
            )
    with state.read(read()) as session:
        assert session.repeated_work.portfolio(value.portfolio_id, read()).version == 1


def test_preview_rows_dedupe_only_same_case_and_reject_stale_preview(state):
    one, two = work(state), work(state, "repeat-case-0002")
    planned = preview(state, [one, one, two])
    assert planned.rows[1].duplicate_of == "1"
    assert planned.rows[2].duplicate_of is None  # Same source identity, distinct review case.
    assert planned.executable_items == 2
    ctx = mutation(key="stale-preview-0001")
    with state.write(ctx) as session:
        with pytest.raises(Conflict, match="Preview"):
            session.repeated_work.create_batch(
                ConfirmBatch(input=planned.input, preview_sha256="0" * 64), ctx
            )
    missing = BatchInput(
        title="Invalid",
        policy_version="test-v1",
        rows=[BatchRow(row_id="original-row-42", case_id="absent")],
    )
    with state.read(read()) as session:
        invalid = session.repeated_work.preview_batch(missing, read())
    assert invalid.rows[0].error == "CASE_UNAVAILABLE"
    assert invalid.rows[0].row_id == "original-row-42"


def test_restart_completed_item_and_shared_reuse_exact_usage(state, tmp_path):
    one, two = work(state), work(state, "repeat-case-0002")
    value = batch(state, [one, one, two])
    first = claim(state, value)
    finished = finish(state, first, result(state, one))
    assert finished.items[1].result_revision == one.revision
    assert finished.items[1].state == "duplicate"
    reopened = make_state(tmp_path)
    reopened.initialize()
    next_claim = claim(reopened, value)
    assert next_claim.row_id == "3"
    completed = finish(reopened, next_claim, result(reopened, two, shared_reuse=True))
    assert completed.state == "completed"
    assert claim(reopened, completed) is None
    with reopened.read(read()) as session:
        entries = session.repeated_work.usage(read())["items"]
        assert len(entries) == 2 and sum(e.units for e in entries) == 1
    with pytest.raises(Conflict):
        finish(reopened, next_claim, result(reopened, two))


def test_cancel_invalidates_inflight_lease_resume_keeps_completed(state):
    one, two = work(state), work(state, "repeat-case-0002")
    value = batch(state, [one, two])
    value = finish(state, claim(state, value), result(state, one))
    second = claim(state, value)
    ctx = mutation(key="cancel-batch-0001")
    with state.write(ctx) as session:
        current = session.repeated_work.batch(value.batch_id, ctx)
        cancelled = session.repeated_work.command_batch(
            value.batch_id, "cancel", current.version, ctx
        )
    with pytest.raises(Conflict):
        finish(state, second, result(state, two))
    assert cancelled.items[0].state == "succeeded"
    assert cancelled.items[1].state == "cancelled"
    ctx = mutation(key="resume-batch-0001")
    with state.write(ctx) as session:
        resumed = session.repeated_work.command_batch(
            value.batch_id, "resume", cancelled.version, ctx
        )
    assert claim(state, resumed).row_id == "2"


def test_expired_claim_reuses_logical_operation_and_rejects_stale_completion(state):
    case = work(state)
    value = batch(state, [case])
    first = claim(state, value)
    state._clock.value += timedelta(minutes=6)
    second = claim(state, value)
    assert first.operation_key == second.operation_key
    assert first.lease_token != second.lease_token
    with pytest.raises(Conflict):
        finish(state, first, result(state, case))
    assert finish(state, second, result(state, case)).state == "completed"


def test_comparison_never_removes_from_partial_failed_or_changed_scope(state):
    case = work(state)
    before = result(state, case)
    after = result(state, case, records={}, complete=False)
    assert compare_observations(before, after)["removed"] == []
    assert compare_observations(before, after)["unknown"] == ["test-source:native-a"]
    after.collections[0].complete = True
    after.collections[0].accepted = False
    assert compare_observations(before, after)["removed"] == []
    after.collections[0].accepted = True
    assert compare_observations(before, after)["removed"] == ["test-source:native-a"]
    after.collections[0].comparison_key = "different query"
    comparison = compare_observations(before, after)
    assert comparison["removed"] == [] and comparison["kind"] == "source_scope"


def create_watch(state, case):
    ctx = mutation(key="create-watch-0001")
    with state.write(ctx) as session:
        return session.repeated_work.create_watch(
            WatchContent(
                title="Scoped review watch",
                case_id=case.case_id,
                owner="admin-a",
                policy_version="test-v1",
                interval_hours=1,
                freshness_hours=2,
            ),
            ctx,
        )


def watch_run(state, watch, observation):
    ctx = mutation(key="run-watch-0001")
    with state.write(ctx) as session:
        lease = session.repeated_work.claim_watch(watch.watch_id, ctx)
    assert lease is not None
    with state.write(ctx) as session:
        return session.repeated_work.complete_watch(lease, observation, None, ctx)


def test_watch_truthful_activity_changes_dedup_ack_and_source_outage(state):
    case = work(state)
    watch = create_watch(state, case)
    assert watch.activity == "never_succeeded"
    watch = watch_run(state, watch, result(state, case))
    assert watch.activity == "current"
    ctx = mutation(key="too-soon-0001")
    with state.write(ctx) as session:
        assert session.repeated_work.claim_watch(watch.watch_id, ctx) is None
    state._clock.value += timedelta(hours=1, seconds=1)
    watch = watch_run(state, watch, result(state, case, records={}, complete=False))
    assert watch.last_error == "SOURCE_INCOMPLETE"
    with state.read(read()) as session:
        assert session.repeated_work.changes(read())["items"] == []
    state._clock.value += timedelta(hours=1, seconds=1)
    watch = watch_run(
        state, watch, result(state, case, records={"native-a": canonical_json_hash("changed")})
    )
    with state.read(read()) as session:
        changes = session.repeated_work.changes(read())["items"]
    assert len(changes) == 1 and changes[0].changed == ["test-source:native-a"]
    ctx = mutation(key="ack-change-0001")
    with state.write(ctx) as session:
        acknowledged = session.repeated_work.command_change(
            changes[0].change_id,
            ChangeCommand(
                expected_version=1,
                state="acknowledged",
                owner="admin-a",
                receipt="Reviewed the source change",
            ),
            ctx,
        )
    assert acknowledged.acknowledged_by == "admin-a"
    state._clock.value += timedelta(hours=1, seconds=1)
    watch_run(
        state, watch, result(state, case, records={"native-a": canonical_json_hash("changed")})
    )
    with state.read(read()) as session:
        assert len(session.repeated_work.changes(read())["items"]) == 1


def test_watch_crash_reclaim_pins_revision_before_source_commit(state):
    from test_workflows import save

    case = work(state)
    watch = create_watch(state, case)
    ctx = mutation(key="watch-crash-0001")
    with state.write(ctx) as session:
        first = session.repeated_work.claim_watch(watch.watch_id, ctx)
    content = case.content.model_copy(deep=True)
    content.note = "Persisted source refresh before callback interruption"
    save(state, case, content, "source-commit-0001")
    state._clock.value += timedelta(minutes=6)
    with state.write(ctx) as session:
        second = session.repeated_work.claim_watch(watch.watch_id, ctx)
    assert second.case_revision == first.case_revision == 1
    assert second.operation_key == first.operation_key
    assert second.lease_token != first.lease_token


def test_cancel_after_source_commit_replays_original_input_on_resume(state):
    from test_workflows import save

    case = work(state)
    value = batch(state, [case])
    first = claim(state, value)
    content = case.content.model_copy(deep=True)
    content.note = "Source refresh committed; completion not received"
    save(state, case, content, "source-commit-0001")
    ctx = mutation(key="cancel-committed-0001")
    with state.write(ctx) as session:
        current = session.repeated_work.batch(value.batch_id, ctx)
        cancelled = session.repeated_work.command_batch(
            value.batch_id, "cancel", current.version, ctx
        )
    ctx = mutation(key="resume-committed-0001")
    with state.write(ctx) as session:
        session.repeated_work.command_batch(value.batch_id, "resume", cancelled.version, ctx)
    second = claim(state, value)
    assert second is not None
    assert second.case_revision == first.case_revision == 1
    assert second.operation_key == first.operation_key


def test_partial_retry_new_refresh_key_but_one_completed_unit(state):
    case = work(state)
    value = batch(state, [case])
    first = claim(state, value)
    partial = finish(state, first, result(state, case, complete=False))
    assert partial.state == "partial"
    ctx = mutation(key="retry-partial-0001")
    with state.write(ctx) as session:
        session.repeated_work.command_batch(value.batch_id, "resume", partial.version, ctx)
    second = claim(state, value)
    assert second.operation_key != first.operation_key
    finish(state, second, result(state, case))
    with state.read(read()) as session:
        entries = session.repeated_work.usage(read())["items"]
    assert len(entries) == 1 and entries[0].units == 1 and entries[0].source_calls == 2


def test_acknowledged_transition_reopens_when_evidence_really_recurs(state):
    case = work(state)
    watch = create_watch(state, case)
    watch = watch_run(state, watch, result(state, case))
    state._clock.value += timedelta(hours=1, seconds=1)
    watch = watch_run(
        state, watch, result(state, case, records={"native-a": canonical_json_hash("b")})
    )
    with state.read(read()) as session:
        change = session.repeated_work.changes(read())["items"][0]
    ctx = mutation(key="ack-recurring-0001")
    with state.write(ctx) as session:
        session.repeated_work.command_change(
            change.change_id,
            ChangeCommand(
                expected_version=1,
                state="acknowledged",
                owner="admin-a",
                receipt="First occurrence reviewed",
            ),
            ctx,
        )
    state._clock.value += timedelta(hours=1, seconds=1)
    watch = watch_run(state, watch, result(state, case))
    state._clock.value += timedelta(hours=1, seconds=1)
    watch_run(state, watch, result(state, case, records={"native-a": canonical_json_hash("b")}))
    with state.read(read()) as session:
        recurring = session.repeated_work.change(change.change_id, read())
        changes = session.repeated_work.changes(read())["items"]
    assert recurring.version == 3 and recurring.state == "open"
    assert recurring.acknowledged_by is None and len(changes) == 2


def test_pause_command_and_replay_return_paused_activity(state):
    from cpdi_contracts.repeated_work import UpdateWatch

    case = work(state)
    watch = watch_run(state, create_watch(state, case), result(state, case))
    content = WatchContent.model_validate(
        {key: getattr(watch, key) for key in WatchContent.model_fields}
    )
    content.enabled = False
    request = UpdateWatch(expected_version=watch.version, content=content)
    ctx = mutation(key="pause-watch-0001")
    with state.write(ctx) as session:
        paused = session.repeated_work.update_watch(watch.watch_id, request, ctx)
    assert paused.enabled is False and paused.activity == "paused"
    with state.write(ctx) as session:
        assert session.repeated_work.update_watch(watch.watch_id, request, ctx).activity == "paused"


def export(state, value, version, export_format, key="export-batch-0001", tenant="tenant-a"):
    principal = "admin-a" if tenant == "tenant-a" else "admin-b"
    ctx = mutation(tenant=tenant, principal=principal, key=key)
    with state.write(ctx) as session:
        return session.repeated_work.export_batch(value.batch_id, version, export_format, ctx)


def test_export_keeps_failed_cancelled_and_duplicate_rows_of_the_exact_version(state, tmp_path):
    import csv
    import hashlib
    import io
    import json
    import sqlite3

    from cpdi_contracts.repeated_work import BATCH_EXPORT_HEADERS, BatchResultsExport

    one, two, three = work(state), work(state, "repeat-case-0002"), work(state, "repeat-case-0003")
    planned = preview(state, [one, one, two, three]).input.model_copy(
        update={"title": "=HYPERLINK(1) private batch"}
    )
    with state.read(read()) as session:
        planned = session.repeated_work.preview_batch(planned, read())
    ctx = mutation(key="create-export-batch")
    with state.write(ctx) as session:
        value = session.repeated_work.create_batch(
            ConfirmBatch(input=planned.input, preview_sha256=planned.preview_sha256), ctx
        )
    value = finish(state, claim(state, value), result(state, one))
    failing = claim(state, value)
    assert failing.row_id == "3"
    ctx = mutation(key="fail-export-row")
    with state.write(ctx) as session:
        value = session.repeated_work.complete_item(failing, None, "SOURCE_UNAVAILABLE", ctx)
    ctx = mutation(key="cancel-export-batch")
    with state.write(ctx) as session:
        value = session.repeated_work.command_batch(value.batch_id, "cancel", value.version, ctx)
    assert value.state == "cancelled"

    exported = export(state, value, value.version, "csv")
    assert (
        exported.filename == f"lote-{value.batch_id.lower().replace('_', '-')}-v{value.version}.csv"
    )
    assert exported.sha256 == hashlib.sha256(exported.body.encode()).hexdigest()
    rows = list(csv.reader(io.StringIO(exported.body, newline="")))
    assert tuple(rows[0]) == BATCH_EXPORT_HEADERS and exported.rows == len(rows) - 1 == 4
    table = [dict(zip(BATCH_EXPORT_HEADERS, row, strict=True)) for row in rows[1:]]
    assert [(r["fila"], r["estado"]) for r in table] == [
        ("1", "succeeded"),
        ("2", "duplicate"),
        ("3", "failed"),
        ("4", "cancelled"),
    ]
    assert table[2]["codigo_error"] == "SOURCE_UNAVAILABLE" and table[2]["revision_resultado"] == ""
    assert table[1]["revision_resultado"] == str(one.revision)
    assert all(r["lote_titulo"] == "'=HYPERLINK(1) private batch" for r in table)
    assert exported.neutralized_cells == 4

    document = BatchResultsExport.model_validate_json(
        export(state, value, value.version, "json", "export-batch-0002").body
    )
    assert (document.batch_id, document.version, document.state) == (
        value.batch_id,
        value.version,
        "cancelled",
    )
    assert document.items == value.items
    assert document.state_counts["failed"] == document.state_counts["cancelled"] == 1

    with pytest.raises(Conflict) as stale:
        export(state, value, value.version - 1, "csv", "export-batch-stale")
    assert stale.value.to_error_detail().code == "BATCH_EXPORT_VERSION_CHANGED"
    with pytest.raises(NotFound):
        export(state, value, value.version, "csv", "export-batch-foreign", tenant="tenant-b")
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        events = [
            json.loads(row[0])["event"]
            for row in db.execute("SELECT payload_json FROM audit_audit_event ORDER BY sequence")
        ]
    events = [event for event in events if event["event_type"] == "batch_results_exported"]
    assert len(events) == 2 and all(event["action"] == "case:read" for event in events)
    assert [event["metadata"]["format"] for event in events] == ["csv", "json"]
    assert events[0]["metadata"]["export_sha256"] == exported.sha256
    assert events[0]["metadata"]["version"] == value.version
    assert "HYPERLINK" not in json.dumps(events)


def test_export_above_its_bound_is_refused_not_truncated(state, tmp_path, monkeypatch):
    import sqlite3

    from cpdi_app_state import repeated_work as module
    from cpdi_contracts import ResourceLimitExceeded, canonical_json_dumps

    case = work(state)
    value = batch(state, [case])
    monkeypatch.setattr(module, "MAX_BATCH_EXPORT_BYTES", 64)
    with pytest.raises(ResourceLimitExceeded) as bound:
        export(state, value, value.version, "csv", "export-bytes-bound")
    assert bound.value.to_error_detail().code == "BATCH_EXPORT_BOUND"
    monkeypatch.undo()
    oversized = value.model_copy(
        update={
            "items": [
                value.items[0].model_copy(update={"row_id": str(i), "state": "duplicate"})
                for i in range(101)
            ]
        }
    )
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        db.execute(
            "UPDATE repeat_batch SET payload_json=? WHERE batch_id=?",
            (canonical_json_dumps(oversized), value.batch_id),
        )
    with pytest.raises(ResourceLimitExceeded) as rows:
        export(state, value, value.version, "json", "export-rows-bound")
    assert rows.value.to_error_detail().code == "BATCH_EXPORT_BOUND"


def test_portfolio_watch_coverage_is_member_bound_complete_or_refused(state, monkeypatch):
    from cpdi_app_state import repeated_work as module
    from cpdi_contracts import ResourceLimitExceeded

    one, two = work(state), work(state, "repeat-case-0002")
    ctx = mutation(key="create-coverage-portfolio")
    with state.write(ctx) as session:
        value = session.repeated_work.create_portfolio(
            PortfolioContent(
                title="Watched counterparties",
                owner="admin-a",
                members=[
                    PortfolioMember(case_id=case.case_id, owner="admin-a", relationship="Supplier")
                    for case in (one, two)
                ],
            ),
            ctx,
        )
    first = create_watch(state, one)
    with state.read(read()) as session:
        coverage = session.repeated_work.portfolio_watches(value.portfolio_id, read())
    assert coverage.portfolio_version == value.version
    assert [(m.case_id, [w.watch_id for w in m.watches]) for m in coverage.members] == [
        (one.case_id, [first.watch_id]),
        (two.case_id, []),
    ]
    ctx = mutation(key="create-second-coverage-watch")
    with state.write(ctx) as session:
        second = session.repeated_work.create_watch(
            WatchContent(
                title="Second explicit watch",
                case_id=two.case_id,
                owner="admin-a",
                policy_version="test-v1",
                interval_hours=24,
                freshness_hours=48,
            ),
            ctx,
        )
    with state.read(read()) as session:
        coverage = session.repeated_work.portfolio_watches(value.portfolio_id, read())
    assert [w.watch_id for w in coverage.members[1].watches] == [second.watch_id]
    other = read("tenant-b", "admin-b")
    with state.read(other) as session, pytest.raises(NotFound):
        session.repeated_work.portfolio_watches(value.portfolio_id, other)
    monkeypatch.setattr(module, "MAX_PORTFOLIO_COVERAGE_WATCHES", 1)
    with state.read(read()) as session, pytest.raises(ResourceLimitExceeded) as bound:
        session.repeated_work.portfolio_watches(value.portfolio_id, read())
    assert bound.value.to_error_detail().code == "PORTFOLIO_WATCH_COVERAGE_BOUND"
