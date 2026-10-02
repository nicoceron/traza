"""Submitted-document retention is a lifecycle command, not an alternate deletion owner."""

from datetime import timedelta

import pytest
from test_app_state import initialized_state, make_state, mutation, read
from test_documents import PAGE, clean_pdf, internal, principal, work_once
from test_kyb import OWNERSHIP, exchange, issue, portal, portal_upload, published
from test_workflows import create

from cpdi_contracts import Conflict, Forbidden, NotFound, Unauthorized, canonical_json_hash
from cpdi_contracts.document_retention import RetireSubmittedDocument
from cpdi_contracts.documents import CorrectExtraction, PurgeOutcome, RecordExtraction
from cpdi_contracts.kyb import Attestation, DraftContent, SaveDraft, SubmitKybRequest
from cpdi_contracts.lifecycle import HoldCommand, LifecycleCommand


def submitted(state):
    state.register_internal_service("report-callback")
    work = create(state)
    issued = issue(state, work, published(state))
    request_id, _, token = exchange(state, issued.link.get_secret_value())
    view = portal_upload(state, request_id, token)
    work_once(state, clean_pdf, "scan")
    work_once(state, clean_pdf, "extract")
    ctx = portal(request_id, "complete-draft")
    with state.write(ctx) as session:
        saved = session.kyb.save_draft(
            token,
            SaveDraft(
                expected_version=0,
                content=DraftContent(
                    values={"legal_name": "Fixture supplier", "founded": "2019-03-01"},
                    ownership=OWNERSHIP,
                    ownership_as_of="2026-09-01",
                ),
            ),
            ctx,
        )
    ctx = portal(request_id, "submit-document")
    with state.write(ctx) as session:
        receipt = session.kyb.submit(
            token,
            SubmitKybRequest(
                expected_draft_version=1,
                draft_sha256=saved.draft_sha256,
                attestation=Attestation(
                    signer_name="Fixture signer", signer_role="Representative", accepted=True
                ),
            ),
            ctx,
        )
    with state.read(read()) as session:
        doc = session.documents.get(view.document.document_id, read()).document
    return work, doc, receipt


def restrict(state, case_id, deadline=None):
    ctx = mutation(key="restrict-for-retention")
    with state.write(ctx) as session:
        return session.lifecycle.update(
            case_id,
            LifecycleCommand(
                expected_version=0,
                access="restricted",
                retain_until=deadline or state._clock.value,
                reason="The explicit fixture retention period has elapsed.",
            ),
            ctx,
        )


def plan(state, document_id):
    with state.read(read()) as session:
        return session.document_retention.plan(document_id, read())


def command(value):
    return RetireSubmittedDocument(
        expected_revision=value.document_revision,
        plan_sha256=value.sha256,
        confirm_document_id=value.document_id,
        reason="Remove this expired submitted document.",
    )


def retire(state, doc, body, key="retire-document", actor="admin-a"):
    ctx = mutation(key=key, principal=actor)
    with state.write(ctx) as session:
        return session.document_retention.retire(doc.document_id, body, ctx)


def snapshot(state):
    with state._database.connection() as db:
        return {
            table: db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()  # noqa: S608
            for table in (
                "document_revision",
                "document_content",
                "document_state",
                "document_operation",
                "audit_audit_event",
            )
        }


def test_retains_original_hashes_removes_all_private_versions_and_replays_exact_command(tmp_path):
    state = initialized_state(tmp_path)
    work, doc, submitted_receipt = submitted(state)
    body = RecordExtraction(
        document_id=doc.document_id,
        document_revision=doc.revision,
        document_sha256=doc.sha256,
        page_number=1,
        method="text_layer_span",
        start=0,
        end=12,
        quote=PAGE[:12],
        label="Recorded name",
        value="First private value",
    )
    ctx = mutation(key="record-before-retention")
    with state.write(ctx) as session:
        original = session.documents.record_extraction(body, ctx)
    ctx = mutation(key="correct-before-retention")
    with state.write(ctx) as session:
        session.documents.correct_extraction(
            original.extraction.extraction_id,
            CorrectExtraction(
                expected_revision=1,
                expected_sha256=original.extraction.sha256,
                replacement={**body.model_dump(), "value": "Corrected private value"},
                reason="Correct the transcription against this retained page.",
            ),
            ctx,
        )
    restrict(state, work.case_id)
    preview = plan(state, doc.document_id)
    assert preview.eligible and preview.extraction_revisions == 2 and preview.content_rows >= 7
    request = command(preview)
    accepted = retire(state, doc, request)
    assert accepted.document.quarantine == "deletion_pending"
    assert not accepted.document.deletion.object_deleted
    assert accepted.document.deletion.retention.content_bytes_removed == preview.content_bytes
    assert accepted.document.deletion.content_rows_removed == preview.content_rows
    assert not accepted.content_available and accepted.display_name is None
    with state._database.connection() as db:
        assert db.execute("SELECT count(*) FROM document_content").fetchone()[0] == 0
        assert (
            db.execute("SELECT sha256 FROM kyb_submission").fetchone()[0]
            == submitted_receipt.sha256
        )
        assert db.execute("SELECT count(*) FROM document_extraction_revision").fetchone()[0] == 2
    assert work_once(state, clean_pdf, "purge")[0].state == "deleted"
    restarted = make_state(tmp_path)
    restarted._id_factory = state._id_factory
    restarted._clock.value = state._clock.value
    assert retire(restarted, doc, request) == accepted
    with restarted.read(read()) as session:
        current = session.document_retention.metadata(doc.document_id, read())
        assert current.document.deletion.object_deleted
        assert current.document.deletion.retention == accepted.document.deletion.retention
        assert (
            session.document_retention.metadata(doc.document_id, read(), doc.revision).document
            == doc
        )
        digest = canonical_json_hash(
            {
                "action": "document.retention:" + doc.document_id,
                "body": request.model_dump(mode="json"),
            }
        )
        receipt = session.document_retention.operation("retire-document", digest, read())
        assert receipt.revision == accepted.document.revision
        with pytest.raises(NotFound):
            session.documents.get(doc.document_id, read())


@pytest.mark.parametrize("condition", ["active", "future", "hold", "not-submitted"])
def test_scope_deadline_hold_and_submission_are_explicit_blockers(tmp_path, condition):
    state = initialized_state(tmp_path)
    work, doc, _ = submitted(state)
    if condition != "active":
        restrict(
            state,
            work.case_id,
            state._clock.value + timedelta(days=1) if condition == "future" else None,
        )
    if condition == "hold":
        ctx = mutation(key="hold-retention")
        with state.write(ctx) as session:
            session.lifecycle.hold(
                work.case_id,
                HoldCommand(expected_version=1, reason="Preserve this historical submission."),
                ctx,
            )
    if condition == "not-submitted":
        # A separate, ordinary document does not gain this submitted-only path.
        from test_documents import upload

        other = create(state, key="other-case")
        doc = upload(state, other, key="ordinary-document").document
    preview = plan(state, doc.document_id)
    assert not preview.eligible
    with pytest.raises(Conflict, match="blockers"):
        retire(state, doc, command(preview))


def test_stale_hold_preview_rollback_and_current_authorization(tmp_path, monkeypatch):
    state = initialized_state(tmp_path)
    work, doc, _ = submitted(state)
    viewer = principal(state, "viewer", "retention viewer")
    restrict(state, work.case_id)
    request = command(plan(state, doc.document_id))
    with pytest.raises(Forbidden):
        retire(state, doc, request, actor=viewer)
    with state.read(read("tenant-b", "admin-b")) as session:
        with pytest.raises(NotFound):
            session.document_retention.plan(doc.document_id, read("tenant-b", "admin-b"))
    # Failure after private text removal must roll back text, revision, job and receipt.
    ctx = mutation(key="retire-document")
    before = snapshot(state)
    with state.write(ctx) as session:
        monkeypatch.setattr(
            session.document_retention,
            "_audit",
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("audit failed")),
        )
        with pytest.raises(RuntimeError, match="audit failed"):
            session.document_retention.retire(doc.document_id, request, ctx)
    assert snapshot(state) == before
    ctx = mutation(key="hold-after-preview")
    with state.write(ctx) as session:
        session.lifecycle.hold(
            work.case_id,
            HoldCommand(expected_version=1, reason="New preservation requirement."),
            ctx,
        )
    with pytest.raises(Conflict, match="preview changed"):
        retire(state, doc, request)
    with state._database.connection() as db:
        assert db.execute("SELECT count(*) FROM document_content").fetchone()[0] > 0


def test_purge_failure_restart_and_stale_lease_do_not_claim_file_removal(tmp_path):
    state = initialized_state(tmp_path)
    work, doc, _ = submitted(state)
    restrict(state, work.case_id)
    accepted = retire(state, doc, command(plan(state, doc.document_id)))
    ctx = internal("crash-purge")
    with state.write(ctx) as session:
        claim = session.documents.claim(session.documents.due(ctx).items[0], ctx)
    state._clock.value += timedelta(minutes=6)
    restarted = make_state(tmp_path)
    restarted._id_factory = state._id_factory
    restarted._clock.value = state._clock.value
    work_once(
        restarted,
        lambda _: PurgeOutcome(deleted=False, reason_code="OBJECT_DELETE_FAILED"),
        "failed-purge",
    )
    with restarted.write(ctx) as session:
        with pytest.raises(Conflict):
            session.documents.complete(claim, PurgeOutcome(deleted=True), ctx)
    with restarted.read(read()) as session:
        current = session.document_retention.metadata(doc.document_id, read()).document
        assert current.quarantine == "deletion_pending" and not current.deletion.object_deleted
        assert current.deletion.retention == accepted.document.deletion.retention
    restarted._clock.value += timedelta(minutes=16)
    work_once(restarted, clean_pdf, "recovered-purge")
    with restarted.read(read()) as session:
        assert session.document_retention.metadata(
            doc.document_id, read()
        ).document.deletion.object_deleted


def test_revoked_actor_cannot_replay_or_read_retained_metadata(tmp_path):
    state = initialized_state(tmp_path)
    work, doc, _ = submitted(state)
    operator = principal(state, "workspace_admin", "retention operator")
    restrict(state, work.case_id)
    request = command(plan(state, doc.document_id))
    accepted = retire(state, doc, request, actor=operator)
    ctx = mutation(key="revoke-retention-operator")
    with state.write(ctx) as session:
        session.principals.revoke_api_client(operator, ctx)
    with pytest.raises((Forbidden, Unauthorized)):
        retire(state, doc, request, actor=operator)
    with pytest.raises((Forbidden, Unauthorized)):
        with state.read(read(principal=operator)) as session:
            session.document_retention.metadata(doc.document_id, read(principal=operator))
    with state.read(read()) as session:
        assert (
            session.document_retention.metadata(doc.document_id, read()).document
            == accepted.document
        )


def test_historical_deletion_payload_hash_is_unchanged_by_absent_retention_field():
    from cpdi_contracts.documents import DeletionReceipt

    original = {
        "requested_by": "actor",
        "requested_at": "2026-08-27T12:00:00Z",
        "reason": "An existing retained deletion.",
        "object_sha256": "a" * 64,
        "object_size_bytes": 100,
        "content_rows_removed": 3,
        "object_deleted": False,
        "object_deleted_at": None,
    }
    restored = DeletionReceipt.model_validate(original).model_dump(mode="json")
    assert restored == original
    assert canonical_json_hash(restored) == canonical_json_hash(original)
