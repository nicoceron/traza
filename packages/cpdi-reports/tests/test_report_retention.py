"""Actual P05/P03/P18 artifact removal and immutable family history."""

# ruff: noqa: S608 -- table names below are fixed test-owned tuples, never request inputs.

import pytest
from test_retained_report_derivatives import Clock, contents, mutation, read, reports, select

from cpdi_contracts import Conflict, NotFound
from cpdi_contracts.lifecycle import LifecycleCommand
from cpdi_contracts.report_retention import RetireReportFamily
from cpdi_contracts.report_views import CreateReportDerivative
from cpdi_object_store import LocalFilesystemObjectStore, ReportArtifactPurgeStore
from cpdi_reports import ReportPublication, ReportRetentionService

__all__ = ["reports"]


def service(env):
    return ReportRetentionService(
        env.state,
        ReportArtifactPurgeStore(
            LocalFilesystemObjectStore(env.path / "objects", purgeable_prefixes=("reports/",))
        ),
        ReportPublication(env.state),
        env.store,
    )


def restrict(env):
    ctx = mutation("restrict-for-report-retention")
    with env.state.write(ctx) as session:
        return session.lifecycle.update(
            env.work.case_id,
            LifecycleCommand(
                expected_version=0,
                access="restricted",
                retain_until=Clock().now_utc(),
                reason="Explicit isolated expired report retention.",
            ),
            ctx,
        )


def command(plan):
    return RetireReportFamily(
        plan_sha256=plan.sha256,
        confirm_report_id=plan.selected_report_id,
        reason="Remove this exact isolated expired report family.",
    )


def test_original_and_derivative_artifacts_removed_without_rewriting_history(reports):
    original_bytes = contents(reports, reports.original)
    selection = select(reports)
    preview = reports.views.preview(
        reports.work.case_id, str(reports.original.report_id), selection, read()
    )
    derivative = reports.views.create(
        reports.work.case_id,
        str(reports.original.report_id),
        CreateReportDerivative(**selection.model_dump(), preview_sha256=preview.sha256),
        mutation("derive-retention-fixture"),
    )
    derived = reports.executor.run(derivative.report_id, read())
    assert derived.status == "ready_for_review"
    with reports.state._database.connection() as db:
        before = {
            table: [tuple(row) for row in db.execute(f"SELECT * FROM {table}")]
            for table in ("reports_report_request", "work_revision", "report_derivative")
        }

    restrict(reports)
    owner = service(reports)
    plan = owner.plan(str(reports.original.report_id), read())
    assert not plan.blockers and len(plan.family) == 2 and plan.artifact_count == 8
    ctx = mutation("retire-family")
    admission = owner.retire(str(reports.original.report_id), command(plan), ctx)
    assert owner.retire(str(reports.original.report_id), command(plan), ctx) == admission
    with reports.state.read(read()) as session:
        assert not session.report_retention.status(admission.sha256, read()).completed
        with pytest.raises(NotFound):
            session.reports.get(reports.original.report_id, read())
    status = owner.resume(admission.sha256, mutation("resume-removal"))
    assert status.completed and len(status.outcomes) == 8
    assert all(
        not reports.store.exists(a.object.key)
        for r in (reports.original, derived)
        for a in r.result.artifacts
    )
    assert owner.resume(admission.sha256, mutation("replay-completed-removal")) == status
    # Immutable admission and historical report/work/derivative payloads are still exact.
    with reports.state._database.connection() as db:
        after = {
            table: [tuple(row) for row in db.execute(f"SELECT * FROM {table}")] for table in before
        }
    assert after == before
    with reports.state.read(read()) as session:
        assert (
            session.report_retention.operation(
                ctx.idempotency_key, admission.request_sha256, read()
            )
            == admission
        )
    assert len(original_bytes) == 4


def test_stale_preview_and_hold_refuse_without_any_delete(reports):
    from cpdi_contracts.lifecycle import HoldCommand

    owner = service(reports)
    restrict(reports)
    plan = owner.plan(str(reports.original.report_id), read())
    ctx = mutation("hold-before-retention")
    with reports.state.write(ctx) as session:
        session.lifecycle.hold(
            reports.work.case_id,
            HoldCommand(expected_version=1, reason="Preserve all report evidence for review."),
            ctx,
        )
    with pytest.raises(Conflict):
        owner.retire(str(reports.original.report_id), command(plan), mutation("stale-removal"))
    assert all(reports.store.exists(a.object.key) for a in reports.original.result.artifacts)


def test_failure_retry_and_audit_rollback_keep_original_receipt(reports, monkeypatch):
    owner = service(reports)
    restrict(reports)
    plan = owner.plan(str(reports.original.report_id), read())
    ctx = mutation("retire-retry")
    admission = owner.retire(str(reports.original.report_id), command(plan), ctx)
    original = owner.store.purge
    calls = []

    def uncertain(report, artifact):
        calls.append(artifact.kind)
        result = original(report, artifact)
        if len(calls) == 1:
            raise OSError("lost delete acknowledgement")
        return result

    monkeypatch.setattr(owner.store, "purge", uncertain)
    partial = owner.resume(admission.sha256, mutation("first-removal"))
    assert not partial.completed and partial.outcomes[0].outcome == "failed"
    complete = owner.resume(admission.sha256, mutation("retry-removal"))
    assert complete.completed and any(o.outcome == "already_absent" for o in complete.outcomes)
    assert owner.retire(str(reports.original.report_id), command(plan), ctx) == admission


def _delayed_render(path, ready, resume, output):
    """A real second P18 process pauses after PDF rendering, before finalization."""
    from pathlib import Path

    from test_retained_report_derivatives import Ids

    from cpdi_app_state import SQLiteApplicationState
    from cpdi_contracts import RunContext
    from cpdi_reports import CaseReportExecution
    from cpdi_reports.renderer import PdfRenderer

    path = Path(path)
    state = SQLiteApplicationState(
        path / "state.sqlite", clock=Clock(), id_factory=Ids(), pepper_file=path / "pepper"
    )
    with state._database.connection() as db:
        report_id = db.execute("SELECT report_id FROM reports_report_request LIMIT 1").fetchone()[0]
    with state.read(read()) as session:
        request = session.reports.get_request(report_id, read())
    real = PdfRenderer.render

    def slow(renderer, *args, **kwargs):
        result = real(renderer, *args, **kwargs)
        ready.set()
        if not resume.wait(30):
            raise RuntimeError("isolated parent did not resume renderer")
        return result

    PdfRenderer.render = slow
    executor = CaseReportExecution(
        state, LocalFilesystemObjectStore(path / "objects"), path / "stale-render", Clock()
    )
    run = RunContext(
        trace_id="stale-report-worker",
        pipeline_run_id="stale-report-worker",
        package_id="P18",
        idempotency_key=request.idempotency_key,
        requested_by=request.requested_by,
    )
    try:
        executor.execute(request, read(), run)
    except Exception as failure:
        output.put(
            failure.to_error_detail().code
            if hasattr(failure, "to_error_detail")
            else type(failure).__name__
        )
    else:
        output.put("incorrectly-published")


def test_actual_delayed_renderer_cannot_recreate_removed_bytes_after_case_reopened(reports):
    import multiprocessing

    context = multiprocessing.get_context("spawn")
    ready, resume, output = context.Event(), context.Event(), context.Queue()
    process = context.Process(
        target=_delayed_render, args=(str(reports.path), ready, resume, output)
    )
    process.start()
    try:
        assert ready.wait(30)
        restrict(reports)
        owner = service(reports)
        plan = owner.plan(str(reports.original.report_id), read())
        admission = owner.retire(
            str(reports.original.report_id), command(plan), mutation("retire-before-old-render")
        )
        assert owner.resume(admission.sha256, mutation("remove-before-old-render")).completed
        ctx = mutation("reopen-case-after-removal")
        with reports.state.write(ctx) as session:
            session.lifecycle.update(
                reports.work.case_id,
                LifecycleCommand(
                    expected_version=1,
                    access="active",
                    retain_until=None,
                    reason="Reopen metadata only after exact artifact removal.",
                ),
                ctx,
            )
        resume.set()
        assert output.get(timeout=30) == "REPORT_CONTENT_REMOVED"
        process.join(10)
        assert process.exitcode == 0
        assert list(reports.store.list_prefix(f"reports/{reports.original.report_id}/")) == []
        with reports.state.read(read()) as session:
            with pytest.raises(NotFound, match="removed"):
                session.reports.get(reports.original.report_id, read())
    finally:
        resume.set()
        if process.is_alive():
            process.kill()
        process.join(5)
        output.close()


def _crash_removal(path, admission, stop_after):
    import os
    import signal
    from pathlib import Path
    from types import SimpleNamespace

    from test_retained_report_derivatives import Ids

    from cpdi_app_state import SQLiteApplicationState

    path = Path(path)
    state = SQLiteApplicationState(
        path / "state.sqlite", clock=Clock(), id_factory=Ids(), pepper_file=path / "pepper"
    )
    owner = service(
        SimpleNamespace(path=path, state=state, store=LocalFilesystemObjectStore(path / "objects"))
    )
    original, count = owner.store.purge, 0

    def after_delete(report, artifact):
        nonlocal count
        result = original(report, artifact)
        count += 1
        if count == stop_after:
            os.kill(os.getpid(), signal.SIGKILL)
        return result

    owner.store.purge = after_delete
    owner.resume(admission, mutation("crashing-removal-worker"))


@pytest.mark.parametrize("stop_after", [1, 2, 3, 4])
def test_actual_process_death_after_delete_preserves_admission_and_retries_absence(
    reports, stop_after
):
    import multiprocessing
    import signal
    from datetime import timedelta
    from types import SimpleNamespace

    owner = service(reports)
    restrict(reports)
    plan = owner.plan(str(reports.original.report_id), read())
    admission = owner.retire(
        str(reports.original.report_id), command(plan), mutation("crash-admit")
    )
    process = multiprocessing.get_context("spawn").Process(
        target=_crash_removal, args=(str(reports.path), admission.sha256, stop_after)
    )
    process.start()
    try:
        process.join(20)
        assert process.exitcode == -signal.SIGKILL
        with reports.state.read(read()) as session:
            interrupted = session.report_retention.status(admission.sha256, read())
        assert not interrupted.completed and len(interrupted.outcomes) == stop_after - 1
        assert (
            sum(not reports.store.exists(a.object.key) for a in reports.original.result.artifacts)
            == stop_after
        )
        # The dead process released flock, but its unexpired P05 lease remains authoritative.
        assert owner.resume(admission.sha256, mutation("still-leased")) == interrupted
        reports.state._clock = SimpleNamespace(
            now_utc=lambda: Clock().now_utc() + timedelta(minutes=3)
        )
        complete = owner.resume(admission.sha256, mutation("explicit-after-expiry"))
        assert (
            complete.completed
            and sum(o.outcome == "already_absent" for o in complete.outcomes) == 1
        )
        assert complete.admission == admission
        assert all(
            not reports.store.exists(a.object.key) for a in reports.original.result.artifacts
        )
    finally:
        if process.is_alive():
            process.kill()
        process.join(5)


def test_publication_excluded_and_sqlite_writer_free_during_object_removal(reports, monkeypatch):
    owner = service(reports)
    restrict(reports)
    plan = owner.plan(str(reports.original.report_id), read())
    admission = owner.retire(
        str(reports.original.report_id), command(plan), mutation("fenced-removal")
    )
    original = owner.store.purge
    observed = []

    def probe(report_id, artifact):
        # Another legitimate P18 publication owner cannot acquire the same permanent lock.
        with pytest.raises(Conflict, match="active"):
            with ReportPublication(reports.state).fence.hold([report_id]):
                pytest.fail("publication interleaved with removal")
        ctx = mutation("independent-writer-" + artifact.kind)
        with reports.state.write(ctx) as session:
            assert session.lifecycle.get(reports.work.case_id, ctx).access == "restricted"
        observed.append(artifact.kind)
        return original(report_id, artifact)

    monkeypatch.setattr(owner.store, "purge", probe)
    assert owner.resume(admission.sha256, mutation("remove-outside-writer")).completed
    assert len(observed) == 4


def test_admission_audit_failure_rolls_back_fence_and_no_blob_removed(reports, monkeypatch):

    owner = service(reports)
    restrict(reports)
    plan = owner.plan(str(reports.original.report_id), read())

    def reject(*args, **kwargs):
        raise RuntimeError("injected audit failure")

    with reports.state.read(read()) as session:
        lifecycle_type = type(session.lifecycle)
    monkeypatch.setattr(lifecycle_type, "_audit", reject)
    with pytest.raises(RuntimeError, match="audit"):
        owner.retire(str(reports.original.report_id), command(plan), mutation("audit-refusal"))
    with reports.state._database.connection() as db:
        for table in (
            "report_removal_admission",
            "report_removal_member",
            "report_removal_outcome",
        ):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
    assert all(reports.store.exists(a.object.key) for a in reports.original.result.artifacts)


def test_new_derivative_between_review_and_confirmation_is_not_silently_omitted(reports):
    owner = service(reports)
    # A review may be taken while active, but cannot yet authorize deletion.
    old = owner.plan(str(reports.original.report_id), read())
    selection = select(reports)
    preview = reports.views.preview(
        reports.work.case_id, str(reports.original.report_id), selection, read()
    )
    derivative = reports.views.create(
        reports.work.case_id,
        str(reports.original.report_id),
        CreateReportDerivative(**selection.model_dump(), preview_sha256=preview.sha256),
        mutation("new-derivative-after-plan"),
    )
    assert reports.executor.run(derivative.report_id, read()).status == "ready_for_review"
    restrict(reports)
    with pytest.raises(Conflict, match="current"):
        owner.retire(str(reports.original.report_id), command(old), mutation("stale-family-plan"))
    current = owner.plan(str(reports.original.report_id), read())
    assert len(current.family) == 2 and current.artifact_count == 8
    assert all(reports.store.exists(a.object.key) for m in current.family for a in m.artifacts)


def test_missing_removal_fence_under_current_schema_refuses_reads(reports):
    from cpdi_contracts import IntegrityFailure

    with reports.state._database.connection() as db:
        db.execute("DROP TABLE report_removal_member")
    with reports.state.read(read()) as session:
        with pytest.raises(IntegrityFailure, match="fence is missing"):
            session.reports.get(reports.original.report_id, read())
