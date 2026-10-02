"""Real SQLite/P03/P18 reports: immutable originals and redacted artifacts."""

import io
from datetime import UTC, date, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pypdf import PdfReader

from cpdi_app_state import SQLiteApplicationState
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    MutationContext,
    ReadContext,
    canonical_json_hash,
)
from cpdi_contracts.report_views import CreateReportDerivative, SelectReportFields
from cpdi_contracts.workflows import (
    CreateWorkRequest,
    IssueWorkReport,
    UpdateWorkRequest,
    WorkContent,
    WorkDecision,
    WorkEvidence,
    WorkScope,
)
from cpdi_object_store import LocalFilesystemObjectStore
from cpdi_reports import CaseReportExecution, CaseReportService, RetainedReportService

CANARY = "PRIVATE_CANARY_MUST_NOT_BE_EXPORTED_54fd891"


class Clock:
    def now_utc(self):
        return datetime(2026, 10, 2, 12, tzinfo=UTC)


class Ids:
    def new_uuid(self):
        return str(uuid4())


def read(tenant="report-tenant", actor="report-actor"):
    return ReadContext(
        trace_id="retained-report-test",
        principal_id=actor,
        tenant_id=tenant,
        purpose_code="report_generation",
    )


def mutation(key, tenant="report-tenant", actor="report-actor"):
    return MutationContext(
        **read(tenant, actor).model_dump(exclude={"roles", "as_of"}), idempotency_key=key
    )


@pytest.fixture
def reports(tmp_path, request):
    pepper = tmp_path / "pepper"
    pepper.write_bytes(b"p" * 32)
    pepper.chmod(0o600)
    state = SQLiteApplicationState(
        tmp_path / "state.sqlite", clock=Clock(), id_factory=Ids(), pepper_file=pepper
    )
    state.initialize()
    state.bootstrap_tenant("report-tenant", "report-actor")
    state.bootstrap_tenant("other-tenant", "other-actor")
    state.register_internal_service("report-callback")
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    executor = CaseReportService(
        state, CaseReportExecution(state, store, tmp_path / "render", Clock())
    )
    views = RetainedReportService(state, store)
    payload = {"name": CANARY, "source_id": "isolated"}
    evidence = WorkEvidence(
        evidence_id="isolated-evidence",
        kind="directory",
        source_identity="test-only",
        source_revision="isolated-r1",
        payload=payload,
        sha256=canonical_json_hash(payload),
        complete=True,
        observed_at=Clock().now_utc(),
    )
    command = CreateWorkRequest(
        kind="relationship",
        title=CANARY,
        candidate_ids=["company-candidate-" + "a" * 64],
        content=WorkContent(
            owner="report-actor",
            scope=WorkScope(
                question="Allowed question", geography="National", as_of=date(2026, 10, 2)
            ),
            note=CANARY,
        ),
    )
    ctx = mutation("create-case")
    with state.write(ctx) as session:
        work = session.workflows.create(command, [evidence], ctx)
    changed = work.content.model_copy(deep=True)
    changed.decision = WorkDecision(
        disposition=getattr(request, "param", "needs_information"), rationale=CANARY
    )
    ctx = mutation("case-decision")
    with state.write(ctx) as session:
        work = session.workflows.update(
            work.case_id, UpdateWorkRequest(expected_revision=work.revision, content=changed), ctx
        )
    ctx = mutation("original-report")
    with state.write(ctx) as session:
        requested = session.workflows.request_report(
            work.case_id, IssueWorkReport(expected_revision=work.revision), ctx
        )
    original = executor.run(str(requested.report_id), read())
    assert original.status == "ready_for_review", original.safe_error_code
    return SimpleNamespace(
        state=state,
        store=store,
        executor=executor,
        views=views,
        original=original,
        work=work,
        path=tmp_path,
        pepper=pepper,
    )


def select(reports, field_ids=None):
    return SelectReportFields(
        parent_version=reports.original.version,
        parent_input_sha256=reports.original.result.input_hash.hex_digest,
        field_ids=sorted(field_ids or ["scope.question"]),
    )


def contents(reports, report):
    result = {}
    for artifact in report.result.artifacts:
        with reports.store.open_reader(artifact.object) as reader:
            result[artifact.kind] = reader.read()
    return result


@pytest.mark.parametrize("reports", ["needs_information", "declined", "expired"], indirect=True)
def test_derivative_all_artifacts_omit_denied_content_and_preserve_original(reports):
    original = contents(reports, reports.original)
    assert CANARY.encode() in original["input_json"]
    view = reports.views.view(
        reports.work.case_id, str(reports.original.report_id), reports.original.version, read()
    )
    assert view.binding.case_revision == reports.work.revision
    assert next(item.value for item in view.fields if item.field_id == "note") == CANARY
    selection = select(reports)
    preview = reports.views.preview(
        reports.work.case_id, str(reports.original.report_id), selection, read()
    )
    body = CreateReportDerivative(**selection.model_dump(), preview_sha256=preview.sha256)
    ctx = mutation("derivative-create")
    receipt = reports.views.create(reports.work.case_id, str(reports.original.report_id), body, ctx)
    assert (
        reports.views.create(reports.work.case_id, str(reports.original.report_id), body, ctx)
        == receipt
    )
    derived = reports.executor.run(receipt.report_id, read())
    assert derived.status == "ready_for_review", derived.safe_error_code
    exported = contents(reports, derived)
    assert set(exported) == {"pdf", "html", "input_json", "evidence_json"}
    for kind, raw in exported.items():
        assert CANARY.encode() not in raw, kind
        assert raw != original[kind]
    denied_outcomes = [
        "Decisión aprobada bajo el alcance",
        "Decisión condicionada:",
        "Relación declinada bajo el alcance",
        "Decisión vencida",
        "Requiere información: no constituye autorización",
    ]
    for outcome in denied_outcomes:
        assert all(outcome.encode() not in raw for raw in exported.values())
    pdf = PdfReader(io.BytesIO(exported["pdf"]))
    assert CANARY not in "\n".join(page.extract_text() for page in pdf.pages)
    assert CANARY not in str(pdf.metadata)
    assert "Allowed question" in "\n".join(page.extract_text() for page in pdf.pages)
    assert b"parent_input_sha256" in exported["input_json"]
    assert b"No permite deducir ausencia de riesgo" in exported["html"]
    assert contents(reports, reports.original) == original
    reopened = reports.views.view(reports.work.case_id, receipt.report_id, derived.version, read())
    assert reopened.derivative and reopened.parent_report_id == str(reports.original.report_id)
    assert [item.field_id for item in reopened.fields] == ["scope.question"]
    with reports.state.read(read()) as session:
        assert (
            session.report_views.operation(ctx.idempotency_key, receipt.request_sha256, read())
            == receipt
        )


def test_view_stays_bound_to_old_input_and_cutoff_after_new_case_head(reports):
    first = reports.views.view(
        reports.work.case_id, str(reports.original.report_id), reports.original.version, read()
    )
    changed = reports.work.content.model_copy(deep=True)
    changed.note = "Later case note must not replace the retained report"
    ctx = mutation("later-head")
    with reports.state.write(ctx) as session:
        session.workflows.update(
            reports.work.case_id,
            UpdateWorkRequest(expected_revision=reports.work.revision, content=changed),
            ctx,
        )
    assert (
        reports.views.view(
            reports.work.case_id, str(reports.original.report_id), reports.original.version, read()
        )
        == first
    )
    with pytest.raises(Conflict, match="version"):
        reports.views.view(
            reports.work.case_id,
            str(reports.original.report_id),
            reports.original.version + 1,
            read(),
        )
    with pytest.raises(ContractViolation):
        reports.views.view(
            reports.work.case_id,
            str(reports.original.report_id),
            reports.original.version,
            read("other-tenant", "other-actor"),
        )


def test_rejects_unknown_fields_changed_hash_preview_and_conflicting_replay(reports):
    original_id = str(reports.original.report_id)
    selection = select(reports, ["scope.question", "note"])
    preview = reports.views.preview(reports.work.case_id, original_id, selection, read())
    body = CreateReportDerivative(**selection.model_dump(), preview_sha256=preview.sha256)
    with pytest.raises(ContractViolation):
        reports.views.preview(
            reports.work.case_id,
            original_id,
            selection.model_copy(update={"field_ids": ["scope.unregistered"]}),
            read(),
        )
    with pytest.raises(Conflict):
        reports.views.preview(
            reports.work.case_id,
            original_id,
            selection.model_copy(update={"parent_input_sha256": "a" * 64}),
            read(),
        )
    with pytest.raises(Conflict):
        reports.views.create(
            reports.work.case_id,
            original_id,
            body.model_copy(update={"preview_sha256": "a" * 64}),
            mutation("bad-preview"),
        )
    receipt = reports.views.create(
        reports.work.case_id, original_id, body, mutation("retained-key")
    )
    with pytest.raises(Conflict):
        reports.views.create(
            reports.work.case_id,
            original_id,
            body.model_copy(update={"field_ids": ["scope.question"]}),
            mutation("retained-key"),
        )
    with reports.state.read(read()) as session:
        assert session.report_views.get(receipt.report_id, read()) == receipt


def test_input_integrity_failure_never_rebuilds_current_work(reports):
    class CorruptReader:
        def open_reader(self, ref):
            with reports.store.open_reader(ref) as stream:
                content = stream.read()
            return io.BytesIO(content[:-1] + b" ")

    service = RetainedReportService(reports.state, CorruptReader())
    with pytest.raises(ContractViolation, match="verification"):
        service.view(
            reports.work.case_id, str(reports.original.report_id), reports.original.version, read()
        )


def test_permission_revoked_during_object_read_prevents_delivery(reports):
    class RevokingReader:
        def open_reader(self, ref):
            with reports.store.open_reader(ref) as stream:
                content = stream.read()
            with reports.state._database.connection() as db:
                db.execute(
                    "UPDATE identity_principal SET active=0 WHERE principal_id='report-actor'"
                )
            return io.BytesIO(content)

    service = RetainedReportService(reports.state, RevokingReader())
    with pytest.raises(ContractViolation):
        service.view(
            reports.work.case_id, str(reports.original.report_id), reports.original.version, read()
        )


def make_derivative(reports, key="new-derived"):
    original_id = str(reports.original.report_id)
    selection = select(reports)
    preview = reports.views.preview(reports.work.case_id, original_id, selection, read())
    return reports.views.create(
        reports.work.case_id,
        original_id,
        CreateReportDerivative(**selection.model_dump(), preview_sha256=preview.sha256),
        mutation(key),
    )


def test_revocation_during_final_artifact_io_cannot_publish_ready_report(reports):
    receipt = make_derivative(reports)

    class RevokingStore:
        def put_file(self, *args, **kwargs):
            return reports.store.put_file(*args, **kwargs)

        def open_reader(self, ref):
            stream = reports.store.open_reader(ref)
            if ref.content_type == "application/pdf":
                with reports.state._database.connection() as db:
                    db.execute(
                        "UPDATE identity_principal SET active=0 WHERE principal_id='report-actor'"
                    )
            return stream

    executor = CaseReportService(
        reports.state,
        CaseReportExecution(reports.state, RevokingStore(), reports.path / "revoked", Clock()),
    )
    try:
        result = executor.run(receipt.report_id, read())
        assert result.status == "failed"
    except ContractViolation:
        # Releasing the execution lease also rechecks the now-revoked actor.
        pass
    with reports.state._database.connection() as db:
        payload = db.execute(
            "SELECT payload_json FROM reports_report_request WHERE report_id=?",
            (receipt.report_id,),
        ).fetchone()[0]
    import json

    assert json.loads(payload)["status"] == "failed"
    assert json.loads(payload)["result"] is None


def test_derivative_share_requires_exact_reviewed_receipt_and_binds_only_child_artifacts(reports):
    from cpdi_contracts.lifecycle import CreateReportShare

    receipt = make_derivative(reports)
    derived = reports.executor.run(receipt.report_id, read())
    assert derived.status == "ready_for_review"
    body = CreateReportShare(
        report_id=receipt.report_id,
        expected_case_revision=reports.work.revision,
        title="Selected question",
        audience="Isolated reviewer",
        rationale="Share the reviewed extract",
        artifact_kinds=["pdf", "html"],
        full_report_acknowledged=True,
        expected_report_version=derived.version,
    )
    ctx = mutation("share-extract")
    with reports.state.write(ctx) as session:
        with pytest.raises(Conflict, match="exact derivative"):
            session.lifecycle.create_share(reports.work.case_id, body, ctx)
        for version in [None, derived.version + 1]:
            with pytest.raises(Conflict, match="report version"):
                session.lifecycle.create_share(
                    reports.work.case_id,
                    body.model_copy(
                        update={
                            "expected_report_version": version,
                            "expected_derivative_sha256": receipt.sha256,
                        }
                    ),
                    ctx,
                )
        created = session.lifecycle.create_share(
            reports.work.case_id,
            body.model_copy(update={"expected_derivative_sha256": receipt.sha256}),
            ctx,
        )
        assert created.share.derivative.derivative_sha256 == receipt.sha256
        assert created.share.derivative.field_count == 1
        assert {a.sha256 for a in created.share.artifacts} == {
            a.artifact_hash.hex_digest
            for a in derived.result.artifacts
            if a.kind in {"pdf", "html"}
        }
        assert session.lifecycle.resolve_secret(created.token.get_secret_value()) == created.share
        public = session.lifecycle.shared_view(created.share)
        assert public.derivative == created.share.derivative
        assert CANARY not in public.model_dump_json()
        assert not {"input_json", "evidence_json"} & {a.kind for a in public.artifacts}


def test_two_retained_reports_preserve_distinct_inputs_after_an_even_newer_head(reports):
    before = reports.views.view(
        reports.work.case_id, str(reports.original.report_id), reports.original.version, read()
    )
    content = reports.work.content.model_copy(deep=True)
    content.note = "Second retained note"
    ctx = mutation("second-revision")
    with reports.state.write(ctx) as session:
        second_work = session.workflows.update(
            reports.work.case_id,
            UpdateWorkRequest(expected_revision=reports.work.revision, content=content),
            ctx,
        )
    ctx = mutation("second-report")
    with reports.state.write(ctx) as session:
        second = session.workflows.request_report(
            reports.work.case_id, IssueWorkReport(expected_revision=second_work.revision), ctx
        )
    second = reports.executor.run(str(second.report_id), read())
    assert second.status == "ready_for_review"
    after = reports.views.view(reports.work.case_id, str(second.report_id), second.version, read())
    content.note = "Third current head is not in either report"
    ctx = mutation("third-head")
    with reports.state.write(ctx) as session:
        session.workflows.update(
            reports.work.case_id,
            UpdateWorkRequest(expected_revision=second_work.revision, content=content),
            ctx,
        )
    assert (
        reports.views.view(
            reports.work.case_id, str(reports.original.report_id), reports.original.version, read()
        )
        == before
    )
    assert (
        reports.views.view(reports.work.case_id, str(second.report_id), second.version, read())
        == after
    )
    assert before.binding.input_sha256 != after.binding.input_sha256
    assert before.binding.work_sha256 != after.binding.work_sha256
    assert next(x.value for x in before.fields if x.field_id == "note") == CANARY
    assert next(x.value for x in after.fields if x.field_id == "note") == "Second retained note"


def test_lineage_is_immutable_and_replays_after_restart(reports):
    import sqlite3

    receipt = make_derivative(reports, "durable-derivative")
    with reports.state._database.connection() as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "UPDATE report_derivative SET request_sha256=? WHERE report_id=?",
                ("f" * 64, receipt.report_id),
            )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM report_derivative WHERE report_id=?", (receipt.report_id,))
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    reopened = SQLiteApplicationState(
        reports.path / "state.sqlite", clock=Clock(), id_factory=Ids(), pepper_file=reports.pepper
    )
    reopened.initialize()
    with reopened.read(read()) as session:
        assert (
            session.report_views.operation("durable-derivative", receipt.request_sha256, read())
            == receipt
        )
    reopened.bootstrap_tenant("report-tenant", "second-actor")
    with reopened.read(read(actor="second-actor")) as session:
        with pytest.raises(Conflict):
            session.report_views.operation(
                "durable-derivative", receipt.request_sha256, read(actor="second-actor")
            )


def test_lineage_admission_failure_rolls_back_report_link_and_audit_even_if_caught(reports):
    import sqlite3

    selection = select(reports)
    original_id = str(reports.original.report_id)
    preview = reports.views.preview(reports.work.case_id, original_id, selection, read())
    body = CreateReportDerivative(**selection.model_dump(), preview_sha256=preview.sha256)
    queries = [
        "SELECT count(*) FROM reports_report_request",
        "SELECT count(*) FROM work_report",
        "SELECT count(*) FROM report_derivative",
        "SELECT count(*) FROM audit_audit_event",
    ]
    with reports.state._database.connection() as db:
        before = [db.execute(query).fetchone()[0] for query in queries]
        db.execute(
            "CREATE TRIGGER derivative_test_failure BEFORE INSERT ON report_derivative "
            "BEGIN SELECT RAISE(ABORT, 'isolated derivative failure'); END"
        )
    ctx = mutation("atomic-derivative")
    with reports.state.write(ctx) as session:
        with pytest.raises(sqlite3.IntegrityError, match="isolated derivative failure"):
            session.report_views.create(reports.work.case_id, original_id, body, preview, ctx)
    with reports.state._database.connection() as db:
        assert before == [db.execute(query).fetchone()[0] for query in queries]
        db.execute("DROP TRIGGER derivative_test_failure")
    assert (
        reports.views.create(reports.work.case_id, original_id, body, ctx).parent == preview.parent
    )
