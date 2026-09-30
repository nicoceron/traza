"""Isolated KYB template, capability request, submission and ownership tests."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import timedelta

import pytest
from test_app_state import initialized_state, mutation, read
from test_documents import PDF, clean_pdf, internal, locate, principal, work_once
from test_workflows import body as work_body, create, save

from cpdi_contracts import (
    Conflict,
    ContractViolation,
    Forbidden,
    MutationContext,
    ResourceLimitExceeded,
    Unauthorized,
    canonical_json_hash,
)
from cpdi_contracts.kyb import (
    Attestation,
    CreateKybRequest,
    DraftContent,
    PublishTemplate,
    RevokeKybRequest,
    SaveDraft,
    SubmitKybRequest,
    TemplateContent,
    UpdateTemplateDraft,
)
from cpdi_contracts.ownership import CreateOwnership, ReviewOwnership, ReviseOwnership

TEMPLATE = {
    "name": "Proveedor nacional",
    "purpose_notice": "Usamos esta información para evaluar la relación comercial propuesta.",
    "retention_notice": "Conservamos la respuesta mientras el caso esté vigente.",
    "attestation_text": "Declaro que la información entregada es veraz y completa.",
    "fields": [
        {"field_id": "legal_name", "label": "Razón social"},
        {"field_id": "founded", "label": "Fecha de constitución", "kind": "date"},
        {
            "field_id": "import_license",
            "label": "Licencia de importación",
            "when": [{"field": "activity", "operator": "in", "values": ["Importación"]}],
        },
    ],
    "documents": [
        {
            "document_key": "chamber_certificate",
            "label": "Certificado de existencia",
            "accepted_media_types": ["application/pdf"],
        }
    ],
    "request_ownership": True,
    "change_reason": "Versión inicial aislada para pruebas.",
}
OWNERSHIP = {
    "parties": [
        {"party_id": "holdco", "kind": "entity", "name": "Matriz", "chain_complete": False},
        {"party_id": "ana", "kind": "natural_person", "name": "Ana"},
    ],
    "holdings": [
        {"holder": "holdco", "directness": "direct", "measure": "economic", "percentage": "70"},
        {
            "holder": "ana",
            "target": "holdco",
            "directness": "direct",
            "measure": "economic",
            "percentage": "40",
        },
    ],
}


def published(state):
    ctx = mutation(key="template-create")
    with state.write(ctx) as session:
        draft = session.kyb.create_template(TemplateContent.model_validate(TEMPLATE), ctx)
    ctx = mutation(key="template-publish")
    with state.write(ctx) as session:
        return session.kyb.publish_template(
            draft.template_id,
            PublishTemplate(expected_revision=1, content_sha256=canonical_json_hash(draft.content)),
            ctx,
        )


def issue(state, work, template, key="issue-request", days=7):
    ctx = mutation(key=key)
    request = CreateKybRequest(
        case_id=work.case_id,
        expected_case_revision=work.revision,
        template_id=template.template_id,
        template_revision=template.revision,
        template_sha256=template.sha256,
        recipient={"name": "Contacto Aislado", "organization": "Proveedor Aislado"},
        purpose="Validar la relación de suministro de este caso aislado.",
        expires_in_days=days,
    )
    with state.write(ctx) as session:
        return session.kyb.create_request(request, "https://portal.example.test", ctx)


def portal(request_id, key="portal-operation"):
    return MutationContext(
        trace_id="trace-test",
        principal_id="kyb-request:" + request_id,
        tenant_id="tenant-a",
        purpose_code="kyb_counterparty_capability",
        idempotency_key=key,
    )


def exchange(state, link):
    token = link.split("#request=")[1]
    with state.read(read()) as session:
        _, request_id = session.kyb.resolve_link(token)
    ctx = portal(request_id, "exchange-" + token[:10])
    with state.write(ctx) as session:
        view, session_token, _ = session.kyb.exchange(token, ctx)
    return request_id, view, session_token


def portal_upload(state, request_id, session_token, key="portal-upload"):
    ctx = portal(request_id, key)
    sha = hashlib.sha256(PDF).hexdigest()
    with state.write(ctx) as session:
        binding = session.kyb.upload_binding(
            session_token, "chamber_certificate", "application/pdf", ctx
        )
        session.kyb.count_upload("tenant-a", request_id)
        upload_id, _, _ = session.documents.reserve(
            binding, sha, len(PDF), "application/pdf", locate, ctx
        )
    with state.write(ctx) as session:
        binding = session.kyb.upload_binding(
            session_token, "chamber_certificate", "application/pdf", ctx
        )
        view, _ = session.documents.commit_upload(
            upload_id,
            binding,
            "certificado.pdf",
            canonical_json_hash(key),
            ctx,
            scanner_configured=True,
        )
    return view


def test_template_versions_are_immutable_and_requests_freeze_requirements(tmp_path):
    state = initialized_state(tmp_path)
    template = published(state)
    ctx = mutation(key="template-redraft")
    changed = TemplateContent.model_validate(
        {**TEMPLATE, "fields": TEMPLATE["fields"][:1], "change_reason": "Reducir campos."}
    )
    with state.write(ctx) as session:
        draft = session.kyb.draft_template(
            template.template_id, UpdateTemplateDraft(expected_revision=2, content=changed), ctx
        )
        assert session.kyb.get_template(template.template_id, ctx) == template
    analyst = principal(state, "analyst", "Isolated analyst")
    with state.write(mutation(key="analyst-draft", principal=analyst)) as session:
        with pytest.raises(Forbidden):
            session.kyb.create_template(changed, mutation(key="analyst-draft", principal=analyst))
    request_work = work_body()
    request_work.content.scope.activity = "importación"
    work = create(state, request_work)
    issued = issue(state, work, template)
    request = issued.request
    assert issued.link.get_secret_value().startswith("https://portal.example.test/submit#request=")
    assert [f.field_id for f in request.requirements.fields] == [
        "legal_name",
        "founded",
        "import_license",
    ]
    assert (request.template_sha256, request.email_delivery) == (template.sha256, "not_configured")
    with pytest.raises(Conflict, match="shown once"):
        issue(state, work, template)
    with state.read(read()) as session:
        latest = session.workflows.get(work.case_id, read())
        assert latest.revision == issued.case_revision == work.revision + 1
        task = next(t for t in latest.content.tasks if t.task_id == request.task_id)
        assert task.status == "open" and task.due_date == request.expires_at.date()
        # Publishing a later draft never rewrites what the issued request froze.
        assert session.kyb.get_request(request.request_id, read()).request == request
    assert draft.status == "draft"


def test_portal_draft_upload_submit_replay_and_task_receipt_gate(tmp_path):
    state = initialized_state(tmp_path)
    template = published(state)
    work = create(state)
    issued = issue(state, work, template)
    link = issued.link.get_secret_value()
    request_id, view, session_token = exchange(state, link)
    assert view.status == "open" and view.draft_version == 0
    with state.read(read()) as session:
        opened = session.kyb.get_request(request_id, read())
    assert opened.request.status == "opened" and opened.request.open_count == 1
    draft = DraftContent(values={"legal_name": "Proveedor Aislado SAS"})
    ctx = portal(request_id, "draft-one")
    with state.write(ctx) as session:
        saved = session.kyb.save_draft(
            session_token, SaveDraft(expected_version=0, content=draft), ctx
        )
    assert saved.draft_version == 1
    stale = portal(request_id, "draft-stale")
    with state.write(stale) as session:
        with pytest.raises(Conflict, match="draft changed"):
            session.kyb.save_draft(
                session_token, SaveDraft(expected_version=0, content=draft), stale
            )
    bad = portal(request_id, "draft-extra")
    with state.write(bad) as session:
        with pytest.raises(ContractViolation):
            session.kyb.save_draft(
                session_token,
                SaveDraft(expected_version=1, content=DraftContent(values={"secret": "x"})),
                bad,
            )
    attestation = Attestation(
        signer_name="Contacto Aislado", signer_role="Representante", accepted=True
    )
    submit = SubmitKybRequest(
        expected_draft_version=1, draft_sha256=saved.draft_sha256, attestation=attestation
    )
    early = portal(request_id, "submit-early")
    with state.write(early) as session:
        with pytest.raises(ContractViolation) as incomplete:
            session.kyb.submit(session_token, submit, early)
    problems = incomplete.value.to_error_detail().details["problems"]
    assert "founded:FIELD_REQUIRED" in problems
    assert "chamber_certificate:DOCUMENT_REQUIRED" in problems
    assert "ownership:OWNERSHIP_REQUIRED" in problems
    uploaded = portal_upload(state, request_id, session_token)
    assert uploaded.document.provenance == "counterparty_declaration"
    assert uploaded.document.origin == "counterparty_submission"
    complete = DraftContent.model_validate(
        {
            "values": {"legal_name": "Proveedor Aislado SAS", "founded": "2019-03-01"},
            "ownership": OWNERSHIP,
            "ownership_as_of": "2026-09-01",
        }
    )
    ctx = portal(request_id, "draft-two")
    with state.write(ctx) as session:
        saved = session.kyb.save_draft(
            session_token, SaveDraft(expected_version=1, content=complete), ctx
        )
    submit = SubmitKybRequest(
        expected_draft_version=2, draft_sha256=saved.draft_sha256, attestation=attestation
    )
    ctx = portal(request_id, "submit-final")
    with state.write(ctx) as session:
        receipt = session.kyb.submit(session_token, submit, ctx)
    with state.write(ctx) as session:
        assert session.kyb.submit(session_token, submit, ctx) == receipt
    again = portal(request_id, "submit-again")
    with state.write(again) as session:
        with pytest.raises(Conflict, match="already submitted"):
            session.kyb.submit(session_token, submit, again)
    assert receipt.provenance == "counterparty_declaration"
    assert [d.document_id for d in receipt.documents] == [uploaded.document.document_id]
    with state.read(read()) as session:
        assert session.kyb.portal_view(session_token).receipt == receipt
        with pytest.raises(Unauthorized):
            session.kyb.resolve_link(link.split("#request=")[1])
        state_row = session.kyb.get_request(request_id, read())
        assert state_row.request.receipt_id == receipt.receipt_id
        assert session.kyb.submission(request_id, read()) == receipt
        latest = session.workflows.get(work.case_id, read())
    # The linked task closes only with the exact submission receipt.
    content = latest.content.model_copy(deep=True)
    task = next(t for t in content.tasks if t.task_id == issued.request.task_id)
    task.status, task.receipt = "done", "Recibido por correo"
    with pytest.raises(ContractViolation, match="submission receipt"):
        save(state, latest, content, "close-without-receipt")
    task.receipt = f"Recibo {receipt.receipt_id} revisado."
    closed = save(state, latest, content, "close-with-receipt")
    assert next(t for t in closed.content.tasks if t.task_id == task.task_id).status == "done"
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        assert db.execute("SELECT count(*) FROM kyb_submission_draft").fetchone()[0] == 0
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM kyb_submission")


def test_revoked_and_expired_links_fail_closed_and_withdraw_uploads(tmp_path):
    state = initialized_state(tmp_path)
    template = published(state)
    work = create(state)
    first = issue(state, work, template, key="issue-revoked")
    request_id, _, session_token = exchange(state, first.link.get_secret_value())
    uploaded = portal_upload(state, request_id, session_token)
    with state.read(read()) as session:
        latest = session.workflows.get(work.case_id, read())
    content = latest.content.model_copy(deep=True)
    task = next(t for t in content.tasks if t.task_id == first.request.task_id)
    task.status, task.receipt = "cancelled", "No se requiere"
    with pytest.raises(Conflict, match="Revoke"):
        save(state, latest, content, "cancel-open-task")
    ctx = mutation(key="revoke-request")
    with state.write(ctx) as session:
        revoked = session.kyb.revoke(
            request_id,
            RevokeKybRequest(
                expected_revision=2, reason="El proveedor pidió cambiar el destinatario."
            ),
            ctx,
        )
    assert revoked.effective_status == "revoked"
    with state.read(read()) as session:
        with pytest.raises(Unauthorized):
            session.kyb.resolve_link(first.link.get_secret_value().split("#request=")[1])
        with pytest.raises(Unauthorized):
            session.kyb.portal_view(session_token)
        withdrawn = session.documents.get(uploaded.document.document_id, read())
    assert withdrawn.document.quarantine == "deletion_pending"
    assert withdrawn.display_name is None
    cancelled = save(state, latest, content, "cancel-revoked-task")
    assert (
        next(t for t in cancelled.content.tasks if t.task_id == task.task_id).status == "cancelled"
    )
    second = issue(state, cancelled, template, key="issue-expiring", days=1)
    request_id, _, session_token = exchange(state, second.link.get_secret_value())
    portal_upload(state, request_id, session_token, key="expiring-upload")
    state._clock.value += timedelta(days=1, seconds=1)
    with state.read(read()) as session:
        with pytest.raises(Unauthorized):
            session.kyb.portal_view(session_token)
        assert session.kyb.get_request(request_id, read()).effective_status == "expired"
    worker = internal("expiry-reconcile")
    with state.write(worker) as session:
        assert session.kyb.reconcile_expired(worker) == 1
        assert session.kyb.reconcile_expired(worker) == 0
    purged = work_once(state, clean_pdf, "purge-withdrawn")
    assert sorted(r.state for r in purged) == ["deleted", "deleted"]


def test_upload_bounds_and_foreign_capability_contexts(tmp_path):
    state = initialized_state(tmp_path)
    template = published(state)
    work = create(state)
    issued = issue(state, work, template)
    request_id, _, session_token = exchange(state, issued.link.get_secret_value())
    portal_upload(state, request_id, session_token)
    ctx = portal(request_id, "second-file")
    with state.write(ctx) as session:
        with pytest.raises(Conflict, match="Remove a file"):
            session.kyb.upload_binding(session_token, "chamber_certificate", "application/pdf", ctx)
        with pytest.raises(ContractViolation, match="file type"):
            session.kyb.upload_binding(session_token, "chamber_certificate", "image/png", ctx)
    foreign = portal("kybrequest_other", "foreign-capability")
    with state.write(foreign) as session:
        with pytest.raises(Forbidden):
            session.kyb.upload_binding(
                session_token, "chamber_certificate", "application/pdf", foreign
            )
    with state.write(ctx) as session:
        for _ in range(24):
            session.kyb.count_upload("tenant-a", request_id)
        with pytest.raises(ResourceLimitExceeded):
            session.kyb.count_upload("tenant-a", request_id)


def test_ownership_declaration_review_keeps_provenance(tmp_path):
    state = initialized_state(tmp_path)
    state.register_internal_service("report-callback")
    reviewer = principal(state, "reviewer", "Isolated ownership reviewer")
    work = create(state)
    evidence = work.evidence[0]
    body = CreateOwnership.model_validate(
        {
            "case_id": work.case_id,
            "content": {
                "subject_name": "Proveedor Aislado SAS",
                "as_of": "2026-09-01",
                "provenance": "customer_record",
                "source": {
                    "kind": "case_evidence",
                    "reference_id": evidence.evidence_id,
                    "reference_sha256": evidence.sha256,
                },
                "table": OWNERSHIP,
            },
        }
    )
    ctx = mutation(key="ownership-create")
    with state.write(ctx) as session:
        created = session.ownership.create(body, ctx)
        assert session.ownership.create(body, ctx) == created
    assert created.summary.disclosure == "declared_not_registry_verified"
    assert [(t.declared, t.undeclared) for t in created.summary.totals if t.target is None] == [
        ("70", "30")
    ]
    wrong = body.model_copy(deep=True)
    wrong.content.source.reference_sha256 = "0" * 64
    with state.write(mutation(key="ownership-wrong")) as session:
        with pytest.raises(Conflict):
            session.ownership.create(wrong, mutation(key="ownership-wrong"))
    link = {
        "kind": "case_evidence",
        "reference_id": evidence.evidence_id,
        "reference_sha256": evidence.sha256,
    }
    review = ReviewOwnership.model_validate(
        {
            "expected_revision": 1,
            "review": "accepted",
            "corroboration": "corroborated",
            "links": [link],
            "rationale": "El certificado retenido coincide con la participación declarada.",
        }
    )
    rctx = mutation(key="ownership-review", principal=reviewer)
    with state.write(rctx) as session:
        reviewed = session.ownership.review(created.declaration_id, review, rctx)
    assert reviewed.content.provenance == "customer_record"
    assert reviewed.review == "accepted"
    revised_content = created.content.model_copy(deep=True)
    revised_content.as_of = revised_content.as_of.replace(day=15)
    ctx = mutation(key="ownership-revise")
    with state.write(ctx) as session:
        revised = session.ownership.revise(
            created.declaration_id,
            ReviseOwnership(expected_revision=2, content=revised_content),
            ctx,
        )
    # A content change clears the earlier human judgment instead of inheriting it.
    assert (revised.review, revised.corroboration, revised.links) == (
        "unreviewed",
        "not_corroborated",
        [],
    )
    with state.read(read()) as session:
        history = session.ownership.history(created.declaration_id, read()).items
    assert [item.revision for item in history] == [3, 2, 1]


def test_restriction_and_offboarding_close_documents_and_capabilities(tmp_path):
    from cpdi_contracts import NotFound
    from cpdi_contracts.lifecycle import LifecycleCommand, OffboardWorkspace

    state = initialized_state(tmp_path)
    template = published(state)
    work = create(state)
    issued = issue(state, work, template)
    token = issued.link.get_secret_value().split("#request=")[1]
    request_id, _, session_token = exchange(state, issued.link.get_secret_value())
    uploaded = portal_upload(state, request_id, session_token)
    ctx = mutation(key="restrict-case")
    with state.write(ctx) as session:
        plan = session.lifecycle.retention_plan(work.case_id, ctx)
        session.lifecycle.update(
            work.case_id,
            LifecycleCommand(
                expected_version=0,
                access="restricted",
                retain_until=None,
                reason="Acceso restringido por revisión de retención aislada.",
            ),
            ctx,
        )
    # Retention accounting now includes the document, request and submission stores.
    assert plan.retained_record_counts["document_state"] == 1
    assert plan.retained_record_counts["kyb_request_state"] == 1
    with state.read(read()) as session:
        with pytest.raises(NotFound):
            session.documents.get(uploaded.document.document_id, read())
        with pytest.raises(NotFound):
            session.kyb.list_requests(work.case_id, read())
        with pytest.raises(Unauthorized):
            session.kyb.resolve_link(token)
        with pytest.raises(Unauthorized):
            session.kyb.portal_view(session_token)
    ctx = mutation(key="reopen-case")
    with state.write(ctx) as session:
        session.lifecycle.update(
            work.case_id,
            LifecycleCommand(
                expected_version=1,
                access="active",
                retain_until=None,
                reason="Acceso restablecido tras la revisión aislada.",
            ),
            ctx,
        )
    with state.read(read()) as session:
        assert session.kyb.portal_view(session_token).request_id == request_id
    ctx = mutation(key="offboard-tenant")
    with state.write(ctx) as session:
        session.lifecycle.offboard(
            OffboardWorkspace(
                confirm_tenant_id="tenant-a", reason="Cierre aislado del espacio de trabajo."
            ),
            ctx,
        )
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        assert db.execute("SELECT count(*) FROM kyb_portal_session").fetchone()[0] == 0
    with state.read(read()) as session:
        with pytest.raises(Unauthorized):
            session.kyb.resolve_link(token)
