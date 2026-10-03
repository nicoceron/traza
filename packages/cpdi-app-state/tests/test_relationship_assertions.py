"""Normal P05 owners over synthetic directory/document evidence; no external sources."""

import sqlite3

import pytest
from test_app_state import initialized_state, make_state, mutation, read
from test_documents import clean_pdf, principal, upload, work_once
from test_identity_mappings import evidence, work as identity_work
from test_workflows import save

from cpdi_app_state.workflow_identity import WorkflowDirectoryRepository
from cpdi_contracts import Conflict, ContractViolation, Forbidden, NotFound, canonical_json_hash
from cpdi_contracts.documents import (
    DeleteDocument,
    ExtractedPage,
    ExtractionOutcome,
    RecordExtraction,
    ReviewExtraction,
)
from cpdi_contracts.relationship_assertions import (
    RecordRelationship,
    ReviewRelationship,
    WithdrawRelationship,
)
from cpdi_contracts.workflows import RefreshWorkRequest

TEXT = "Isolated test company a operates the Synthetic Warehouse. No official verification."
VALUE = "Synthetic Warehouse"


def fixture(state):
    work = identity_work(state)
    uploaded = upload(state, work)
    work_once(state, clean_pdf, "relationship-scan")
    work_once(
        state,
        lambda _: ExtractionOutcome(
            status="completed",
            page_count=1,
            pages=[ExtractedPage(page_number=1, text=TEXT, truncated=False)],
        ),
        "relationship-extract",
    )
    with state.read(read()) as session:
        doc = session.documents.get(uploaded.document.document_id, read()).document
    ctx = mutation(key="relationship-extraction")
    with state.write(ctx) as session:
        extract = session.documents.record_extraction(
            RecordExtraction(
                document_id=doc.document_id,
                document_revision=doc.revision,
                document_sha256=doc.sha256,
                page_number=1,
                method="text_layer_span",
                start=0,
                end=len(TEXT),
                quote=TEXT,
                label="Declared operating site",
                value=VALUE,
            ),
            ctx,
        ).extraction
    reviewer = principal(state, "reviewer", "relationship-reviewer")
    ctx = mutation(principal=reviewer, key="relationship-extract-review")
    with state.write(ctx) as session:
        extract = session.documents.review_extraction(
            extract.extraction_id,
            ReviewExtraction(
                expected_revision=extract.revision,
                review="accepted",
                corroboration="not_corroborated",
                rationale="Independent human review of this exact synthetic span.",
            ),
            ctx,
        ).extraction
    citation = dict(
        kind="document_extraction",
        document_id=doc.document_id,
        document_revision=doc.revision,
        document_sha256=doc.sha256,
        extraction_id=extract.extraction_id,
        extraction_revision=extract.revision,
        extraction_sha256=extract.sha256,
    )
    body = RecordRelationship(
        expected_revision=work.revision,
        expected_sha256=work.sha256,
        assertion_id="declared-site",
        terms={
            "source": {
                "kind": "directory",
                "evidence_id": work.evidence[0].evidence_id,
                "evidence_sha256": work.evidence[0].sha256,
            },
            "target": {"kind": "document", "entity_kind": "site", "citation": citation},
            "relation": "operates_at",
            "as_of": "2026-08-27",
            "valid_from": "2026-01-01",
            "valid_to": "2026-12-31",
        },
        citations=[citation],
        rationale="Human assertion of operation only, not property ownership.",
    )
    return work, body, reviewer, doc, extract


def record(state, work, body, *, key="relationship-record", actor="admin-a"):
    ctx = mutation(principal=actor, key=key)
    with state.write(ctx) as session:
        return session.workflows.record_relationship(work.case_id, body, ctx)


def interpret(state, work, context=None):
    ctx = context or read()
    with state.read(ctx) as session:
        return session.workflows.relationship_assertions(work.case_id, ctx, work.revision)


def review(state, work, actor, *, outcome="accepted", key="relationship-review"):
    item = work.content.relationship_assertions[0]
    body = ReviewRelationship(
        expected_revision=work.revision,
        expected_sha256=work.sha256,
        assertion_sha256=item.sha256,
        review=outcome,
        rationale="Independent review retains the exact declared relationship limits.",
    )
    ctx = mutation(principal=actor, key=key)
    with state.write(ctx) as session:
        return session.workflows.review_relationship(work.case_id, item.assertion_id, body, ctx)


def test_legacy_bytes_exact_receipt_replay_restart_and_no_private_text_copy(tmp_path):
    state = initialized_state(tmp_path)
    work, body, reviewer, _, _ = fixture(state)
    assert "relationship_assertions" not in work.content.model_dump(mode="json")
    saved = record(state, work, body)
    item = saved.content.relationship_assertions[0]
    assert item.review == "proposed" and item.material_authors == ["admin-a"]
    assert TEXT not in item.model_dump_json() and VALUE not in item.model_dump_json()
    assert record(state, work, body) == saved
    viewed = interpret(state, saved).items[0]
    assert viewed.target_label == VALUE and viewed.quotes == [TEXT]
    assert viewed.date_coverage == "within_declared_interval"
    with pytest.raises(Forbidden, match="separate reviewer"):
        review(state, saved, "admin-a")
    accepted = review(state, saved, reviewer)
    assert accepted.content.relationship_assertions[0].review == "accepted"
    assert interpret(state, saved).items[0].evidence_state == "assertion_changed"
    assert interpret(state, saved).items[0].quotes == []
    reopened = make_state(tmp_path)
    reopened.initialize()
    with reopened.read(read()) as session:
        assert session.workflows.get(work.case_id, read(), 1) == work
        assert session.workflows.get(work.case_id, read()) == accepted
        digest = canonical_json_hash(
            {"action": f"relationship-record:{work.case_id}", "body": body.model_dump(mode="json")}
        )
        assert session.workflows.operation("relationship-record", digest, read()) == saved
    assert record(reopened, work, body) == saved  # replay precedes stale expected work


def test_document_review_and_deletion_withhold_current_support_without_rewriting(tmp_path):
    state = initialized_state(tmp_path)
    work, body, reviewer, doc, extract = fixture(state)
    saved = review(state, record(state, work, body), reviewer)
    frozen = saved.model_dump_json()
    ctx = mutation(principal=reviewer, key="change-document-review")
    with state.write(ctx) as session:
        session.documents.review_extraction(
            extract.extraction_id,
            ReviewExtraction(
                expected_revision=extract.revision,
                review="rejected",
                corroboration="not_corroborated",
                rationale="New review rejects the original synthetic extraction.",
            ),
            ctx,
        )
    current = interpret(state, saved).items[0]
    assert current.evidence_state == "evidence_changed"
    assert current.quotes == [] and current.target_label is None
    ctx = mutation(key="delete-source-document")
    with state.write(ctx) as session:
        session.documents.request_deletion(
            doc.document_id,
            DeleteDocument(
                expected_revision=doc.revision,
                reason="Remove isolated document content.",
                confirm_document_id=doc.document_id,
            ),
            ctx,
        )
    assert interpret(state, saved).items[0].evidence_state == "evidence_unavailable"
    with state.read(read()) as session:
        assert (
            session.workflows.get(work.case_id, read(), saved.revision).model_dump_json() == frozen
        )
        assert session.workflows.relationship_gaps(saved, read())
    # An explicit withdrawal preserves references but needs no deleted quote.
    ctx = mutation(key="withdraw-after-delete")
    with state.write(ctx) as session:
        result = session.workflows.review_relationship(
            work.case_id,
            "declared-site",
            WithdrawRelationship(
                expected_revision=saved.revision,
                expected_sha256=saved.sha256,
                assertion_sha256=saved.content.relationship_assertions[0].sha256,
                rationale="Withdraw reliance on this deleted documentary support.",
            ),
            ctx,
            withdraw=True,
        )
    assert interpret(state, result).items[0].evidence_state == "withdrawn"


@pytest.mark.parametrize(
    "fault", ["work_hash", "source_hash", "document_hash", "foreign_case", "cross_tenant"]
)
def test_exact_binding_refusal_keeps_work_and_operation_absent(tmp_path, fault):
    state = initialized_state(tmp_path)
    work, body, _, _, _ = fixture(state)
    ctx = mutation(key="refused-relationship")
    if fault == "work_hash":
        body.expected_sha256 = "f" * 64
    elif fault == "source_hash":
        body.terms.source.evidence_sha256 = "f" * 64
    elif fault == "document_hash":
        body.terms.target.citation.document_sha256 = "f" * 64
    elif fault == "foreign_case":
        other = identity_work(state, "b")
        body.expected_revision, body.expected_sha256 = other.revision, other.sha256
        body.terms.source.evidence_id = other.evidence[0].evidence_id
        body.terms.source.evidence_sha256 = other.evidence[0].sha256
        work = other
    else:
        ctx = mutation("tenant-b", "admin-b", "refused-relationship")
    with state.write(ctx) as session:
        with pytest.raises((Conflict, ContractViolation, NotFound)):
            session.workflows.record_relationship(work.case_id, body, ctx)
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read()) == work
        assert (
            session.workflows.operation(
                ctx.idempotency_key,
                canonical_json_hash(
                    {
                        "action": f"relationship-record:{work.case_id}",
                        "body": body.model_dump(mode="json"),
                    }
                ),
                read(),
            )
            is None
        )


def test_source_refresh_scope_change_generic_guard_and_atomic_audit_failure(tmp_path, monkeypatch):
    state = initialized_state(tmp_path)
    work, body, _, _, _ = fixture(state)
    saved = record(state, work, body)
    content = saved.content.model_copy(deep=True)
    content.relationship_assertions = []
    with pytest.raises(ContractViolation, match="dedicated relationship"):
        save(state, saved, content, "generic-remove")
    ctx = mutation(key="relationship-directory-refresh")
    with state.write(ctx) as session:
        refreshed = WorkflowDirectoryRepository(session.workflows._r).capture_directory(
            saved.case_id,
            RefreshWorkRequest(expected_revision=saved.revision),
            [evidence(revision="test-v2")],
            ctx,
        )
    assert interpret(state, refreshed).items[0].evidence_state == "evidence_changed"
    content = refreshed.content.model_copy(deep=True)
    content.scope.activity = "Changed review scope"
    changed = save(state, refreshed, content, "change-relationship-scope")
    assert interpret(state, changed).items[0].evidence_state == "scope_changed"
    # Catching failure inside an otherwise successful outer transaction still rolls back.
    next_body = body.model_copy(deep=True)
    next_body.expected_revision, next_body.expected_sha256 = changed.revision, changed.sha256
    next_body.prior_sha256 = changed.content.relationship_assertions[0].sha256
    next_body.terms.source.evidence_sha256 = next(
        item.sha256
        for item in changed.evidence
        if item.evidence_id == body.terms.source.evidence_id
    )
    ctx = mutation(key="audit-fails-relationship")
    with state.write(ctx) as session:
        # Dedicated owner creates its own normal WorkflowRepository, so fail the shared audit port.
        monkeypatch.setattr(
            session.workflows._r,
            "append_audit",
            lambda *args, **kwargs: (_ for _ in ()).throw(
                sqlite3.OperationalError("injected audit failure")
            ),
        )
        with pytest.raises(sqlite3.OperationalError, match="injected audit"):
            session.workflows.record_relationship(work.case_id, next_body, ctx)
        assert session.workflows.get(work.case_id, read()) == changed


def test_revoked_reviewer_cannot_replay_or_read_private_labels(tmp_path):
    state = initialized_state(tmp_path)
    work, body, reviewer, _, _ = fixture(state)
    saved = record(state, work, body)
    accepted = review(state, saved, reviewer)
    ctx = mutation(key="revoke-relationship-reviewer")
    with state.write(ctx) as session:
        session.principals.revoke_api_client(reviewer, ctx)
    from cpdi_contracts import Unauthorized

    with pytest.raises((Forbidden, Unauthorized)):
        interpret(state, accepted, read(principal=reviewer))
    with pytest.raises((Forbidden, Unauthorized)):
        review(state, saved, reviewer)


def test_correction_stales_support_and_replacement_retains_all_material_authors(tmp_path):
    from cpdi_contracts.documents import CorrectExtraction, CorrectionValue

    state = initialized_state(tmp_path)
    work, body, reviewer, doc, extract = fixture(state)
    saved = record(state, work, body)
    replacement = body.model_copy(deep=True)
    replacement.expected_revision, replacement.expected_sha256 = saved.revision, saved.sha256
    replacement.prior_sha256 = saved.content.relationship_assertions[0].sha256
    replacement.rationale = "Another analyst makes this exact private declaration."
    changed = record(state, saved, replacement, key="second-author", actor=reviewer)
    assert changed.content.relationship_assertions[0].material_authors == sorted(
        ["admin-a", reviewer]
    )
    with pytest.raises(Forbidden, match="separate reviewer"):
        review(state, changed, reviewer, key="second-author-self-review")
    with pytest.raises(Forbidden, match="separate reviewer"):
        review(state, changed, "admin-a", key="original-author-self-review")
    ctx = mutation(key="correct-relationship-document")
    with state.write(ctx) as session:
        session.documents.correct_extraction(
            extract.extraction_id,
            CorrectExtraction(
                expected_revision=extract.revision,
                expected_sha256=extract.sha256,
                replacement=CorrectionValue(
                    document_id=doc.document_id,
                    document_revision=doc.revision,
                    document_sha256=doc.sha256,
                    page_number=1,
                    method="text_layer_span",
                    start=0,
                    end=len(TEXT),
                    quote=TEXT,
                    label="Corrected declared site",
                    value="Warehouse",
                ),
                reason="Narrow the exact literal endpoint value without rewriting history.",
            ),
            ctx,
        )
    assert interpret(state, changed).items[0].evidence_state == "evidence_changed"
    assert interpret(state, changed).items[0].target_label is None
    assert interpret(state, changed).items[0].quotes == []
    # Same key retains its old receipt despite a later correction.
    assert record(state, saved, replacement, key="second-author", actor=reviewer) == changed


def test_unreviewed_document_can_be_proposed_but_not_accepted_and_incomplete_directory_refuses(
    tmp_path,
):
    state = initialized_state(tmp_path)
    work, body, reviewer, doc, _ = fixture(state)
    ctx = mutation(key="extra-unreviewed-extraction")
    with state.write(ctx) as session:
        value = session.documents.record_extraction(
            RecordExtraction(
                document_id=doc.document_id,
                document_revision=doc.revision,
                document_sha256=doc.sha256,
                page_number=1,
                method="text_layer_span",
                start=0,
                end=len(TEXT),
                quote=TEXT,
                label="Unreviewed literal site",
                value=VALUE,
            ),
            ctx,
        ).extraction
    selection = body.terms.target.citation.model_copy(
        update={
            "extraction_id": value.extraction_id,
            "extraction_revision": value.revision,
            "extraction_sha256": value.sha256,
        }
    )
    body.terms.target.citation = selection
    body.citations = [selection]
    saved = record(state, work, body)
    with pytest.raises(ContractViolation, match="extractions first"):
        review(state, saved, reviewer)
    ctx = mutation(key="incomplete-company-refresh")
    with state.write(ctx) as session:
        changed = WorkflowDirectoryRepository(session.workflows._r).capture_directory(
            saved.case_id,
            RefreshWorkRequest(expected_revision=saved.revision),
            [evidence(complete=False)],
            ctx,
        )
    assert interpret(state, changed).items[0].evidence_state == "evidence_changed"
    body.expected_revision, body.expected_sha256 = changed.revision, changed.sha256
    body.prior_sha256 = saved.content.relationship_assertions[0].sha256
    with pytest.raises(ContractViolation, match="Incomplete observations"):
        record(state, changed, body, key="incomplete-company-proposal")


def test_directory_quarantine_hides_current_text_but_preserves_saved_references(tmp_path):
    from cpdi_contracts.source_operations import CapabilityDecisionCommand

    state = initialized_state(tmp_path)
    work, body, reviewer, _, _ = fixture(state)
    saved = review(state, record(state, work, body), reviewer)
    ctx = mutation(key="quarantine-relationship-directory")
    with state.write(ctx) as session:
        session.source_operations.decide(
            "company_directory",
            CapabilityDecisionCommand(
                expected_revision=None,
                action="quarantine",
                reason="Isolated source integrity investigation requires withholding current use.",
                customer_message="Directorio temporalmente no disponible.",
            ),
            ctx,
            gates=[],
            index_sha256="a" * 64,
        )
    item = interpret(state, saved).items[0]
    assert item.evidence_state == "evidence_unavailable"
    assert item.source_label is None and item.target_label is None and item.quotes == []
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read(), saved.revision) == saved
        assert session.workflows.relationship_gaps(saved, read()) == [
            "RELATIONSHIP_REVIEW_REQUIRED:declared-site"
        ]


def test_generic_create_cannot_manufacture_assertion_or_leave_case_side_effects(tmp_path):
    from test_workflows import body as create_body

    state = initialized_state(tmp_path)
    work, body, _, _, _ = fixture(state)
    saved = record(state, work, body)
    request = create_body()
    request.content.relationship_assertions = saved.content.relationship_assertions
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        before = db.execute("SELECT count(*) FROM cases_case").fetchone()[0]
    ctx = mutation(key="generic-assertion-injection")
    with state.write(ctx) as session:
        with pytest.raises(ContractViolation, match="dedicated relationship"):
            session.workflows.create(request, work.evidence, ctx)
        assert (
            session.workflows.operation(
                ctx.idempotency_key,
                canonical_json_hash(
                    {
                        "action": "create",
                        "body": request.model_dump(mode="json"),
                    }
                ),
                ctx,
            )
            is None
        )
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        assert db.execute("SELECT count(*) FROM cases_case").fetchone()[0] == before


def test_reduced_reviewer_role_replays_original_receipt_but_cannot_decide_again(tmp_path):
    from test_identity import invite, login

    from cpdi_contracts.identity import UpdateMember

    state = initialized_state(tmp_path)
    work, body, _, _, _ = fixture(state)
    signed_in = login(state, invitation=invite(state, role="reviewer"))
    saved = record(state, work, body)
    accepted = review(state, saved, signed_in.principal_id)
    ctx = mutation(key="reduce-assertion-reviewer-role")
    with state.write(ctx) as session:
        session.identity.update_member(
            signed_in.principal_id,
            UpdateMember(
                role="analyst",
                active=True,
                expected_version=1,
            ),
            ctx,
        )
    # This new P05 context resolves current membership. No external IdP is claimed.
    assert review(state, saved, signed_in.principal_id) == accepted
    with pytest.raises(Forbidden):
        review(
            state,
            accepted,
            signed_in.principal_id,
            outcome="disputed",
            key="new-decision-after-downgrade",
        )
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read()) == accepted
