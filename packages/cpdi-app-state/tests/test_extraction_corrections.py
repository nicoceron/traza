"""Append-only correction, exact current support and deletable private history."""

import sqlite3

import pytest
from test_app_state import initialized_state, make_state, mutation, read
from test_documents import PAGE, principal, released

from cpdi_contracts import Conflict, ContractViolation, Forbidden, NotFound, canonical_json_hash
from cpdi_contracts.documents import (
    CorrectExtraction,
    DeleteDocument,
    RecordExtraction,
    ReviewExtraction,
)


def setup(state):
    state.register_internal_service("report-callback")
    work, view = released(state)
    doc = view.document
    body = RecordExtraction(
        document_id=doc.document_id,
        document_revision=doc.revision,
        document_sha256=doc.sha256,
        page_number=1,
        method="text_layer_span",
        start=0,
        end=12,
        quote=PAGE[:12],
        label="Legal name",
        value="Mistaken value",
    )
    ctx = mutation(key="record-value")
    with state.write(ctx) as session:
        original = session.documents.record_extraction(body, ctx)
    return work, doc, body, original


def command(original, body, value="Corrected value"):
    return CorrectExtraction(
        expected_revision=original.extraction.revision,
        expected_sha256=original.extraction.sha256,
        replacement={**body.model_dump(mode="json"), "value": value},
        reason="Correct the transcription against the retained source page.",
    )


def correct(state, original, body, key="correction", actor="admin-a"):
    ctx = mutation(key=key, principal=actor)
    with state.write(ctx) as session:
        return session.documents.correct_extraction(original.extraction.extraction_id, body, ctx)


def test_same_identity_retains_exact_private_history_and_replays_after_new_review(tmp_path):
    state = initialized_state(tmp_path)
    _, _, body, original = setup(state)
    reviewer = principal(state, "reviewer", "correction reviewer")
    ctx = mutation(key="accepted-first", principal=reviewer)
    with state.write(ctx) as session:
        accepted = session.documents.review_extraction(
            original.extraction.extraction_id,
            ReviewExtraction(
                expected_revision=1,
                review="accepted",
                corroboration="not_corroborated",
                rationale="Reviewed against the attached source.",
            ),
            ctx,
        )
    request = command(accepted, body)
    changed = correct(state, original, request)
    assert changed.extraction.revision == 3
    assert changed.extraction.previous_sha256 == accepted.extraction.sha256
    assert changed.extraction.review == "unreviewed"
    assert changed.extraction.corroboration == "not_corroborated"
    assert changed.extraction.links == []
    with state.read(read()) as session:
        assert (
            session.documents.get_extraction(original.extraction.extraction_id, read(), 1)
            == original
        )
        assert (
            session.documents.get_extraction(original.extraction.extraction_id, read(), 2)
            == accepted
        )
        first = session.documents.extraction_history(
            original.extraction.extraction_id, read(), limit=2
        )
        assert [x.extraction.revision for x in first.items] == [3, 2]
    later = correct(state, changed, command(changed, body, "A further correction"), "correction-2")
    restarted = make_state(tmp_path)
    with restarted.read(read()) as session:
        second = session.documents.extraction_history(
            original.extraction.extraction_id, read(), before=int(first.next_cursor), limit=2
        )
        assert second.items == [original] and second.next_cursor is None
        assert session.documents.get_extraction(original.extraction.extraction_id, read()) == later
    assert correct(restarted, original, request) == changed
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        assert db.execute("SELECT count(*) FROM document_extraction_revision").fetchone()[0] == 4
        assert (
            db.execute(
                "SELECT count(*) FROM document_operation WHERE action='extraction.correct'"
            ).fetchone()[0]
            == 2
        )


def test_stale_exact_hash_invalid_scope_and_source_do_not_append(tmp_path):
    state = initialized_state(tmp_path)
    _, doc, body, original = setup(state)
    request = command(original, body)
    with pytest.raises(Conflict):
        correct(state, original, request.model_copy(update={"expected_sha256": "0" * 64}))
    with pytest.raises(ContractViolation):
        correct(
            state,
            original,
            request.model_copy(
                update={
                    "replacement": request.replacement.model_copy(
                        update={"document_id": "another-document"}
                    )
                }
            ),
        )
    with pytest.raises(Conflict):
        correct(
            state,
            original,
            request.model_copy(
                update={
                    "replacement": request.replacement.model_copy(
                        update={"quote": "invented source"}
                    )
                }
            ),
        )
    with pytest.raises(ContractViolation):
        correct(state, original, command(original, body, original.value))
    changed = correct(state, original, request)
    with pytest.raises(Conflict):
        correct(state, original, request, "stale-new-command")
    ctx = mutation("tenant-b", "admin-b", key="other-tenant")
    with state.write(ctx) as session:
        with pytest.raises(NotFound):
            session.documents.correct_extraction(original.extraction.extraction_id, request, ctx)
    with state.read(read("tenant-b", "admin-b")) as session:
        with pytest.raises(NotFound):
            session.documents.extraction_history(
                original.extraction.extraction_id, read("tenant-b", "admin-b")
            )
    assert changed.extraction.document_id == doc.document_id


def test_correcting_reviewer_cannot_accept_their_own_new_value(tmp_path):
    state = initialized_state(tmp_path)
    _, _, body, original = setup(state)
    reviewer = principal(state, "reviewer", "corrector")
    changed = correct(state, original, command(original, body), actor=reviewer)
    assert changed.extraction.recorded_by == reviewer
    ctx = mutation(key="self-accept-correction", principal=reviewer)
    with state.write(ctx) as session:
        with pytest.raises(Forbidden, match="separate reviewer"):
            session.documents.review_extraction(
                original.extraction.extraction_id,
                ReviewExtraction(
                    expected_revision=2,
                    review="accepted",
                    corroboration="not_corroborated",
                    rationale="Attempt to accept own correction.",
                ),
                ctx,
            )


def test_audit_failure_rolls_back_revision_private_content_and_receipt(tmp_path, monkeypatch):
    state = initialized_state(tmp_path)
    _, _, body, original = setup(state)
    ctx = mutation(key="correction")
    with state.write(ctx) as session:
        before = session.documents._r._db.execute(
            "SELECT count(*) FROM document_content"
        ).fetchone()[0]

        def fail(*args, **kwargs):
            raise RuntimeError("audit unavailable")

        monkeypatch.setattr(session.documents, "_audit", fail)
        with pytest.raises(RuntimeError):
            session.documents.correct_extraction(
                original.extraction.extraction_id, command(original, body), ctx
            )
        assert session.documents.get_extraction(original.extraction.extraction_id, ctx) == original
        assert (
            session.documents._r._db.execute("SELECT count(*) FROM document_content").fetchone()[0]
            == before
        )
        assert (
            session.documents._r._db.execute(
                "SELECT count(*) FROM document_operation WHERE action='extraction.correct'"
            ).fetchone()[0]
            == 0
        )


def test_all_private_revision_content_is_removed_by_normal_deletion(tmp_path):
    state = initialized_state(tmp_path)
    _, doc, body, original = setup(state)
    changed = correct(state, original, command(original, body))
    ctx = mutation(key="delete-corrected")
    with state.write(ctx) as session:
        session.documents.request_deletion(
            doc.document_id,
            DeleteDocument(
                expected_revision=doc.revision,
                confirm_document_id=doc.document_id,
                reason="Delete all isolated document private content.",
            ),
            ctx,
        )
        history = session.documents.extraction_history(original.extraction.extraction_id, ctx)
        assert [x.extraction for x in history.items] == [changed.extraction, original.extraction]
        assert all(x.quote is None and x.value is None for x in history.items)
        assert (
            session.documents._r._db.execute(
                "SELECT count(*) FROM document_content WHERE document_id=?", (doc.document_id,)
            ).fetchone()[0]
            == 0
        )
    with pytest.raises(Conflict):
        correct(state, changed, command(changed, body, "No release"), "after-delete")


def test_correction_invalidates_current_commercial_support_not_retained_work(tmp_path):
    from test_commercial_assessments import assess, document_citation, fit, opportunity, view

    state = initialized_state(tmp_path)
    work = opportunity(state)
    citation = document_citation(state, work)
    retained = assess(state, work, fit(work).model_copy(update={"citations": [citation]}))
    assert view(state, retained).items[0].status == "current_human_assessment"
    with state.read(read()) as session:
        original = session.documents.get_extraction(citation.extraction_id, read())
    replacement = RecordExtraction(
        document_id=citation.document_id,
        document_revision=citation.document_revision,
        document_sha256=citation.document_sha256,
        page_number=1,
        method="text_layer_span",
        start=0,
        end=len(PAGE),
        quote=PAGE,
        label=original.extraction.label,
        value="Changed assertion",
    )
    correct(state, original, command(original, replacement))
    current = view(state, retained).items[0]
    assert current.status == "evidence_changed" and current.quotes == []
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read(), retained.revision) == retained
    with pytest.raises(ContractViolation):
        assess(
            state,
            retained,
            fit(retained).model_copy(update={"citations": [citation]}),
            "fresh-old-citation",
        )


def test_correction_quote_preserves_exact_whitespace_and_unicode(tmp_path):
    state = initialized_state(tmp_path)
    _, _, body, original = setup(state)
    # Boundary whitespace belongs to the source span, never silently trim it.
    start = PAGE.index(" Ejemplo")
    request = command(original, body)
    request.replacement = request.replacement.model_copy(
        update={"start": start, "end": start + 8, "quote": PAGE[start : start + 8]}
    )
    request = CorrectExtraction.model_validate(request.model_dump(mode="json"))
    changed = correct(state, original, request)
    assert changed.quote == " Ejemplo"
    assert canonical_json_hash(changed.quote) == changed.extraction.locator.quote_sha256


def test_current_member_revocation_blocks_history_and_old_command_replay(tmp_path):
    from test_identity import invite, login

    from cpdi_contracts import Unauthorized
    from cpdi_contracts.identity import UpdateMember

    state = initialized_state(tmp_path)
    _, _, body, original = setup(state)
    member = login(state, invitation=invite(state))
    request = command(original, body)
    changed = correct(state, original, request, actor=member.principal_id)
    ctx = mutation(key="correction", principal=member.principal_id)
    with state.read(ctx) as session:
        first = session.documents.extraction_history(
            original.extraction.extraction_id, ctx, limit=1
        )
        assert first.items == [changed]
    admin = mutation(key="revoke-correction-reader")
    with state.write(admin) as session:
        session.identity.update_member(
            member.principal_id,
            UpdateMember(role="viewer", active=False, expected_version=1),
            admin,
        )
    with pytest.raises((Forbidden, Unauthorized)):
        with state.read(ctx) as session:
            session.documents.extraction_history(
                original.extraction.extraction_id, ctx, before=int(first.next_cursor)
            )
    with pytest.raises((Forbidden, Unauthorized)):
        correct(state, original, request, actor=member.principal_id)


def test_corrupt_corrected_private_text_refuses_without_legacy_fallback(tmp_path):
    from cpdi_contracts import IntegrityFailure

    state = initialized_state(tmp_path)
    _, _, body, original = setup(state)
    changed = correct(state, original, command(original, body))
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        db.execute(
            "DELETE FROM document_content WHERE kind='value' AND item_key=?",
            (f"{changed.extraction.extraction_id}@{changed.extraction.value_sha256}",),
        )
    with state.read(read()) as session:
        with pytest.raises(IntegrityFailure):
            session.documents.get_extraction(original.extraction.extraction_id, read())
        assert (
            session.documents.get_extraction(original.extraction.extraction_id, read(), 1)
            == original
        )
