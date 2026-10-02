"""Real immutable P05 workflow citations; source/document data are isolated fixtures."""

import sqlite3

import pytest
from test_app_state import initialized_state, make_state, mutation, read
from test_documents import PAGE, clean_pdf, upload, work_once
from test_opportunities import saved
from test_workflows import body, create, save

from cpdi_contracts import (
    ContractViolation,
    IntegrityFailure,
    NotFound,
    canonical_json_hash,
)
from cpdi_contracts.commercial_assessments import (
    AssessmentInterpretation,
    DocumentCitation,
    RecordCommercialAssessment,
    SourceTextCitation,
)
from cpdi_contracts.documents import DeleteDocument, RecordExtraction
from cpdi_contracts.workflows import CreateWorkRequest, WorkEvidence


def opportunity(state):
    _, _, _, packet = saved(state)
    content = body().content
    content.scope.offering_kind = packet.intent.offering_kind
    content.scope.specification = packet.intent.specification
    observation = WorkEvidence(
        evidence_id="procurement-source",
        kind="procurement",
        source_identity=packet.snapshot.snapshot_id,
        source_revision=packet.snapshot.source_revision,
        observed_at=packet.snapshot.observed_at,
        complete=True,
        payload=packet.model_dump(mode="json"),
        sha256=canonical_json_hash(packet.model_dump(mode="json")),
    )
    ctx = mutation(key="create-opportunity-work")
    with state.write(ctx) as session:
        return session.workflows.create(
            CreateWorkRequest(
                kind="opportunity",
                title="Isolated fit",
                opportunity_case_id=packet.case_id,
                content=content,
            ),
            [observation],
            ctx,
        )


def fit(work):
    source = work.evidence[0]
    row = source.payload["snapshot"]["rows"][0]
    return RecordCommercialAssessment(
        expected_revision=work.revision,
        assessment_id="fit-packaging",
        kind="specification_fit",
        requirement="The requested packaging",
        conclusion="supported",
        rationale="Human assessment of the cited source text; not an automatic match.",
        citations=[
            SourceTextCitation(
                evidence_id=source.evidence_id,
                evidence_sha256=source.sha256,
                observation_id=row["observation_id"],
                start=0,
                end=len(row["description"]),
                quote_sha256=canonical_json_hash(row["description"]),
            )
        ],
    )


def assess(state, work, request, key="assess-fit-first"):
    ctx = mutation(key=key)
    with state.write(ctx) as session:
        return session.workflows.assess_commercial(work.case_id, request, ctx)


def view(state, work):
    with state.read(read()) as session:
        return session.workflows.commercial_assessments(work.case_id, read(), work.revision)


def document_citation(state, work, text=PAGE):
    state.register_internal_service("report-callback")
    uploaded = upload(state, work)
    work_once(state, clean_pdf, "scan-assessment")
    from cpdi_contracts.documents import ExtractedPage, ExtractionOutcome

    work_once(
        state,
        lambda claim: ExtractionOutcome(
            status="completed",
            page_count=1,
            pages=[ExtractedPage(page_number=1, text=text, truncated=False)],
        ),
        "extract-assessment",
    )
    with state.read(read()) as session:
        doc = session.documents.get(uploaded.document.document_id, read()).document
    ctx = mutation(key="record-assessment-extract")
    with state.write(ctx) as session:
        extraction = session.documents.record_extraction(
            RecordExtraction(
                document_id=doc.document_id,
                document_revision=doc.revision,
                document_sha256=doc.sha256,
                page_number=1,
                method="text_layer_span",
                start=0,
                end=len(text),
                quote=text,
                label="Certificate text",
                value="Isolated test company",
            ),
            ctx,
        ).extraction
    return DocumentCitation(
        extraction_id=extraction.extraction_id,
        extraction_revision=extraction.revision,
        extraction_sha256=extraction.sha256,
        document_id=doc.document_id,
        document_revision=doc.revision,
        document_sha256=doc.sha256,
    )


def test_legacy_hash_preservation_exact_source_replay_restart_and_current_scope(tmp_path):
    state = initialized_state(tmp_path)
    work = opportunity(state)
    assert "commercial_assessments" not in work.content.model_dump(mode="json")
    request = fit(work)
    result = assess(state, work, request)
    assert result.revision == work.revision + 1
    assert result.content.decision.disposition == "pending"
    assert assess(state, work, request) == result
    current = view(state, result)
    assert current.items[0].status == "current_human_assessment"
    assert current.items[0].quotes == ["Test procurement"]
    assert "Test procurement" not in str(result.content.commercial_assessments[0].model_dump())
    restarted = make_state(tmp_path)
    assert view(restarted, result).model_dump(exclude={"checked_at"}) == current.model_dump(
        exclude={"checked_at"}
    )
    changed = result.content.model_copy(deep=True)
    changed.scope.specification = "Different private specification"
    changed = save(state, result, changed)
    assert view(state, result).items[0].status == "scope_changed"
    assert view(state, result).items[0].quotes == []
    assert assess(state, work, request) == result  # Replay before stale expected revision.
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read(), 1) == work
    assert view(state, changed).items[0].status == "scope_changed"


def test_source_span_hash_selection_and_atomic_failure_refuse(tmp_path):
    state = initialized_state(tmp_path)
    work = opportunity(state)
    request = fit(work)
    bad = request.model_copy(deep=True)
    bad.citations[0].quote_sha256 = "f" * 64
    with pytest.raises(ContractViolation):
        assess(state, work, bad)
    bad = request.model_copy(deep=True)
    bad.citations[0].observation_id = work.evidence[0].payload["snapshot"]["rows"][2][
        "observation_id"
    ]
    with pytest.raises(ContractViolation):
        assess(state, work, bad)
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        db.execute(
            "CREATE TRIGGER reject_assessment_audit BEFORE INSERT ON audit_audit_event "
            "BEGIN SELECT RAISE(ABORT,'test'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        assess(state, work, request)
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read()) == work
        assert (
            session.workflows.operation(
                "assess-fit-first",
                canonical_json_hash(
                    {
                        "action": f"commercial-assessment:{work.case_id}",
                        "body": request.model_dump(mode="json"),
                    }
                ),
                read(),
            )
            is None
        )


def test_no_direct_client_forgery_and_new_qualification_requires_current_fit(tmp_path):
    state = initialized_state(tmp_path)
    work = opportunity(state)
    content = work.content.model_copy(deep=True)
    content.qualification.status = "triage"
    content.qualification.rationale = "Review this opportunity"
    triage = save(state, work, content)
    qualified = triage.content.model_copy(deep=True)
    qualified.qualification.status = "qualified"
    qualified.qualification.fit_reasons = "Unbound legacy text"
    qualified.qualification.next_action = "Ask for evidence"
    with pytest.raises(ContractViolation, match="citation-bound"):
        save(state, triage, qualified, "uncited-qualification")
    bound = assess(state, triage, fit(triage))
    qualified.commercial_assessments = bound.content.commercial_assessments
    result = save(state, bound, qualified, "cited-qualification")
    assert result.content.qualification.status == "qualified"
    changed = result.content.model_copy(deep=True)
    changed.scope.specification = "Different requested product"
    reopened = save(state, result, changed, "qualified-scope-change")
    assert reopened.content.qualification.status == "needs_information"
    assert reopened.reopened_reason == "COMMERCIAL_SCOPE_CHANGED"
    assert view(state, reopened).items[0].status == "scope_changed"
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read(), result.revision) == result
    with pytest.raises(ContractViolation, match="assessment command"):
        save(
            state,
            reopened,
            reopened.content.model_copy(update={"commercial_assessments": []}),
            "remove-assessment-bypass",
        )


def test_document_exact_page_and_current_deletion_without_mutating_snapshot(tmp_path):
    state = initialized_state(tmp_path)
    work = opportunity(state)
    citation = document_citation(state, work)
    request = fit(work).model_copy(update={"citations": [citation]})
    result = assess(state, work, request)
    bound = result.content.commercial_assessments[0]
    assert bound.citations[0].locator.page_number == 1
    assert bound.citations[0].provenance == "customer_record"
    assert view(state, result).items[0].quotes == [PAGE]
    ctx = mutation(key="remove-cited-document")
    with state.write(ctx) as session:
        session.documents.request_deletion(
            citation.document_id,
            DeleteDocument(
                expected_revision=citation.document_revision,
                reason="Remove mistaken isolated document",
                confirm_document_id=citation.document_id,
            ),
            ctx,
        )
    assert view(state, result).items[0].status == "evidence_unavailable"
    assert view(state, result).items[0].quotes == []
    with state.read(read()) as session:
        assert (
            session.workflows.get(work.case_id, read()).content.commercial_assessments[0] == bound
        )


def test_document_same_case_tenant_and_corruption_boundaries(tmp_path):
    state = initialized_state(tmp_path)
    work = opportunity(state)
    other = create(state, key="other-work")
    citation = document_citation(state, other)
    with pytest.raises(ContractViolation):
        assess(state, work, fit(work).model_copy(update={"citations": [citation]}))
    with state.read(read("tenant-b", "admin-b")) as session:
        with pytest.raises(NotFound):
            session.workflows.commercial_assessments(
                work.case_id, read("tenant-b", "admin-b"), work.revision
            )
    result = assess(state, work, fit(work))
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        db.execute(
            "UPDATE work_revision SET sha256=? WHERE case_id=? AND revision=?",
            ("f" * 64, work.case_id, result.revision),
        )
    with pytest.raises(IntegrityFailure):
        view(state, result)


def certificate(state):
    work = create(state, body("shortlist"))
    content = work.content.model_copy(deep=True)
    content.scope.activity = "Supply cleaning products"
    content.scope.specification = "Liquid soap"
    content.shortlist.candidates[0].operating_site = "Isolated factory"
    work = save(state, work, content, "certificate-scope")
    citation = document_citation(
        state,
        work,
        (
            "Isolated test company · Supply cleaning products · Liquid soap · "
            "Isolated factory · Isolated test issuer · 2026-01-01 a 2026-12-31"
        ),
    )
    dimensions = {
        key: {"target": text, "observed": text, "coverage": "within_scope", "citation_indexes": [0]}
        for key, text in {
            "holder": "Isolated test company",
            "activity": content.scope.activity,
            "site": content.shortlist.candidates[0].operating_site,
            "product": content.scope.specification,
        }.items()
    }
    request = RecordCommercialAssessment.model_validate(
        {
            "expected_revision": work.revision,
            "assessment_id": "certificate-one",
            "kind": "certificate_scope",
            "candidate_evidence_id": work.evidence[0].evidence_id,
            "requirement": "Certificate applies to this supplier and purchase",
            "conclusion": "supported",
            "rationale": (
                "An explicit human assessment of declared certificate scope, "
                "not registry verification."
            ),
            "citations": [citation.model_dump(mode="json")],
            "certificate": {
                "document_kind": "supplier_certificate",
                "issuer": "Isolated test issuer",
                **dimensions,
                "valid_from": "2026-01-01",
                "valid_until": "2026-12-31",
            },
        }
    )
    return work, request


def test_certificate_holder_activity_site_product_expiry_and_issuer_distinction(tmp_path):
    from datetime import timedelta

    from pydantic import ValidationError

    state = initialized_state(tmp_path)
    work, request = certificate(state)
    result = assess(state, work, request)
    assert view(state, result).items[0].status == "current_human_assessment"
    for dimension in ("holder", "activity", "site", "product"):
        bad = request.model_copy(deep=True)
        getattr(bad.certificate, dimension).target = "Another target"
        with pytest.raises(ContractViolation, match="scope"):
            assess(
                state,
                result,
                bad.model_copy(update={"expected_revision": result.revision}),
                "wrong-" + dimension,
            )
    bad = request.model_dump(mode="json")
    bad["certificate"]["document_kind"] = "issuer_accreditation"
    with pytest.raises(ValidationError, match="SCOPE_INCOMPLETE"):
        RecordCommercialAssessment.model_validate(bad)
    bad["conclusion"] = "unknown"
    bad["expected_revision"] = result.revision
    issuer = assess(
        state, result, RecordCommercialAssessment.model_validate(bad), "issuer-only-record"
    )
    assert view(state, issuer).items[0].status == "issuer_only"
    state._clock.value += timedelta(days=365)
    assert view(state, result).items[0].status == "expired"
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read(), result.revision) == result


def test_expired_certificate_and_extraction_review_change_cannot_keep_positive_interpretation(
    tmp_path,
):
    from test_documents import principal

    from cpdi_contracts.documents import ReviewExtraction

    state = initialized_state(tmp_path)
    work, request = certificate(state)
    expired = request.model_copy(deep=True)
    expired.certificate.valid_until = expired.certificate.valid_from
    with pytest.raises(ContractViolation):
        assess(state, work, expired)
    result = assess(state, work, request)
    citation = request.citations[0]
    reviewer = principal(state, "reviewer", "citation-reviewer")
    ctx = mutation(principal=reviewer, key="review-certificate-extract")
    with state.write(ctx) as session:
        session.documents.review_extraction(
            citation.extraction_id,
            ReviewExtraction(
                expected_revision=1,
                review="rejected",
                corroboration="not_corroborated",
                rationale="This extraction does not support the recorded assertion.",
            ),
            ctx,
        )
    assert view(state, result).items[0].status == "evidence_changed"
    assert view(state, result).items[0].quotes == []


def test_current_actor_revocation_withholds_historical_citations_and_command_replay(tmp_path):
    from test_identity import invite, login

    from cpdi_contracts import Forbidden, Unauthorized
    from cpdi_contracts.identity import UpdateMember

    state = initialized_state(tmp_path)
    work = opportunity(state)
    member = login(state, invitation=invite(state))
    ctx = mutation(principal=member.principal_id, key="member-commercial-fit")
    request = fit(work)
    with state.write(ctx) as session:
        result = session.workflows.assess_commercial(work.case_id, request, ctx)
    with state.read(ctx) as session:
        assert session.workflows.commercial_assessments(work.case_id, ctx, 2).items[0].quotes
    admin = mutation(key="revoke-commercial-reader")
    with state.write(admin) as session:
        session.identity.update_member(
            member.principal_id,
            UpdateMember(role="viewer", active=False, expected_version=1),
            admin,
        )
    with pytest.raises((Forbidden, Unauthorized)):
        with state.read(ctx) as session:
            session.workflows.commercial_assessments(work.case_id, ctx, result.revision)
    with pytest.raises((Forbidden, Unauthorized)):
        with state.write(ctx) as session:
            session.workflows.assess_commercial(work.case_id, request, ctx)
    assert view(state, result).items[0].quotes


def test_certificate_literal_support_refuses_unrelated_quote_without_append(tmp_path):
    state = initialized_state(tmp_path)
    work, request = certificate(state)
    request.certificate.issuer = "Uncited issuer"
    with pytest.raises(ContractViolation) as failure:
        assess(state, work, request)
    assert failure.value.to_error_detail().code == "CERTIFICATE_TEXT_SUPPORT_REQUIRED"
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read()).sha256 == work.sha256


def test_citation_interpretation_preserves_literal_whitespace_and_unicode(tmp_path):
    state = initialized_state(tmp_path)
    work = opportunity(state)
    quote = "text 😀 with  exact spaces"
    citation = document_citation(state, work, quote)
    result = assess(state, work, fit(work).model_copy(update={"citations": [citation]}))
    interpretation = view(state, result)
    assert interpretation.items[0].quotes == [quote]
    assert canonical_json_hash(interpretation.items[0].quotes[0]) == (
        result.content.commercial_assessments[0].citations[0].quote_sha256
    )


def test_interpretation_response_does_not_normalize_literal_quote_boundaries():
    quote = "  exact source text 😀  "
    item = AssessmentInterpretation(
        assessment_id="fit",
        assessment_sha256="a" * 64,
        status="current_human_assessment",
        quotes=[quote],
    )
    assert item.model_dump(mode="json")["quotes"] == [quote]
    assert canonical_json_hash(item.quotes[0]) == canonical_json_hash(quote)


@pytest.mark.parametrize("stage", ["qualified", "pursuing"])
@pytest.mark.parametrize("conclusion", ["unknown", "contradicted"])
def test_reassessment_reopens_qualification_with_immutable_replay(tmp_path, stage, conclusion):
    state = initialized_state(tmp_path)
    work = opportunity(state)
    content = work.content.model_copy(deep=True)
    content.qualification.status = "triage"
    content.qualification.rationale = "Explicit initial review"
    work = save(state, work, content, "reassess-triage")
    work = assess(state, work, fit(work))
    content = work.content.model_copy(deep=True)
    content.qualification.status = "qualified"
    content.qualification.fit_reasons = "Current cited assessment"
    content.qualification.next_action = "Continue review"
    work = save(state, work, content, "reassess-qualify")
    if stage == "pursuing":
        content = work.content.model_copy(deep=True)
        content.qualification.status = "pursuing"
        work = save(state, work, content, "reassess-pursue")
    request = fit(work).model_copy(update={"conclusion": conclusion})
    result = assess(state, work, request, "reassess")
    assert result.content.qualification.status == "needs_information"
    assert result.content.decision.disposition == "pending"
    assert result.reopened_reason == "COMMERCIAL_ASSESSMENT_CHANGED"
    assert assess(state, work, request, "reassess") == result
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read(), work.revision) == work
    content = result.content.model_copy(deep=True)
    content.qualification.status = stage
    with pytest.raises(ContractViolation, match="citation-bound"):
        save(state, result, content, "unsupported-requalification")
