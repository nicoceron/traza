"""Isolated workflow failure/restart tests, never production records."""

from datetime import UTC, date, datetime

import pytest
from test_app_state import initialized_state as make_initialized_state, make_state, mutation, read

from cpdi_contracts import Conflict, ContractViolation, NotFound, canonical_json_hash
from cpdi_contracts.workflows import (
    CreateWorkRequest,
    IssueWorkReport,
    Shortlist,
    SupplierAssessment,
    SupplierQuote,
    UpdateWorkRequest,
    WorkContent,
    WorkDecision,
    WorkEvidence,
    WorkScope,
    WorkTask,
    quote_comparison,
)


@pytest.fixture
def initialized_state(tmp_path):
    return make_initialized_state(tmp_path)


def evidence():
    payload = {"name": "Isolated test company", "source_id": "test"}
    return WorkEvidence(
        evidence_id="source-one",
        kind="directory",
        source_identity="test-only",
        source_revision="test-r1",
        observed_at=datetime(2026, 8, 27, tzinfo=UTC),
        complete=True,
        payload=payload,
        sha256=canonical_json_hash(payload),
    )


def body(kind="relationship", **updates):
    return CreateWorkRequest(
        kind=kind,
        title="Isolated workflow",
        candidate_ids=["company-candidate-" + "a" * 64],
        content=WorkContent(
            owner="admin-a",
            scope=WorkScope(question="Review", geography="National", as_of=date(2026, 8, 27)),
        ),
        **updates,
    )


def create(state, request=None, key="create-work-0001"):
    ctx = mutation(key=key)
    with state.write(ctx) as session:
        return session.workflows.create(request or body(), [evidence()], ctx)


def save(state, work, content, key="update-work-0001"):
    ctx = mutation(key=key)
    with state.write(ctx) as session:
        return session.workflows.update(
            work.case_id, UpdateWorkRequest(expected_revision=work.revision, content=content), ctx
        )


def test_restart_replay_conflict_and_cross_tenant(initialized_state, tmp_path):
    state = initialized_state
    first = create(state)
    changed = first.content.model_copy(deep=True)
    changed.note = "Customer-only note"
    second = save(state, first, changed)
    assert second.revision == 2 and second.previous_sha256 == first.sha256
    assert create(state) == first
    assert save(state, first, changed) == second
    with pytest.raises(Conflict):
        save(state, first, changed, "different-operation")
    with pytest.raises(Conflict):
        create(state, body().model_copy(update={"title": "Another title"}))
    reopened = make_state(tmp_path)
    reopened.initialize()
    with reopened.read(read()) as session:
        assert session.workflows.get(first.case_id, read()) == second
        assert session.workflows.get(first.case_id, read(), 1) == first
    with state.read(read("tenant-b", "admin-b")) as session:
        with pytest.raises(NotFound):
            session.workflows.get(first.case_id, read("tenant-b", "admin-b"))


def test_atomic_when_caller_catches_bad_owner(initialized_state):
    ctx = mutation(key="bad-owner-operation")
    request = body()
    request.content.owner = "admin-b"
    with initialized_state.write(ctx) as session:
        with pytest.raises(ContractViolation, match="Owner"):
            session.workflows.create(request, [evidence()], ctx)
    with initialized_state.read(read()) as session:
        from cpdi_contracts import CaseFilters, CursorPageRequest

        assert session.cases.list(CaseFilters(), CursorPageRequest(), read()).items == []


def test_approval_gaps_and_revision_reopening(initialized_state):
    work = create(initialized_state)
    content = work.content.model_copy(deep=True)
    content.decision = WorkDecision(disposition="approved", rationale="Not enough evidence")
    with pytest.raises(ContractViolation, match="Required evidence"):
        save(initialized_state, work, content)
    content.decision = WorkDecision(
        disposition="needs_information", rationale="Ownership information unavailable"
    )
    reviewed = save(initialized_state, work, content)
    changed = reviewed.content.model_copy(deep=True)
    changed.scope.question = "A different review"
    reopened = save(initialized_state, reviewed, changed, "scope-change-001")
    assert reopened.content.decision.disposition == "pending"
    assert reopened.reopened_reason == "REVIEW_SCOPE_OR_CHECKS_CHANGED"
    with initialized_state.read(read()) as session:
        assert (
            session.workflows.get(
                work.case_id, read(), reviewed.revision
            ).content.decision.disposition
            == "needs_information"
        )


def test_pagination_and_history(initialized_state):
    first = create(initialized_state)
    second = create(initialized_state, key="create-work-0002")
    with initialized_state.read(read()) as session:
        page = session.workflows.list(read(), limit=1)
        assert page.items[0].case_id == second.case_id and page.next_cursor
        assert (
            session.workflows.list(read(), limit=1, cursor=page.next_cursor).items[0].case_id
            == first.case_id
        )
        with pytest.raises(ContractViolation):
            session.workflows.list(read(), cursor=page.next_cursor, query="changed")


def test_list_filters_by_the_exact_selected_directory_candidate(initialized_state):
    selected, other = "company-candidate-" + "a" * 64, "company-candidate-" + "b" * 64

    def directory(candidate):
        payload = {"candidate_id": candidate, "name": "Isolated test company"}
        return WorkEvidence(
            evidence_id=f"we-{candidate[-8:]}",
            kind="directory",
            source_identity=candidate,
            source_revision="test-r1",
            observed_at=datetime(2026, 8, 27, tzinfo=UTC),
            complete=True,
            payload=payload,
            sha256=canonical_json_hash(payload),
        )

    created = {}
    for candidate, key in ((selected, "candidate-work-0001"), (other, "candidate-work-0002")):
        ctx = mutation(key=key)
        request = body().model_copy(update={"candidate_ids": [candidate]})
        with initialized_state.write(ctx) as session:
            created[candidate] = session.workflows.create(request, [directory(candidate)], ctx)
    with initialized_state.read(read()) as session:
        page = session.workflows.list(read(), candidate_id=selected, kind="relationship")
        assert [item.case_id for item in page.items] == [created[selected].case_id]
        # Title search is never an identity filter: both cases share one title.
        assert len(session.workflows.list(read(), query="Isolated workflow").items) == 2
        with pytest.raises(ContractViolation):
            session.workflows.list(read(), candidate_id="Isolated test company")
    with initialized_state.read(read("tenant-b", "admin-b")) as session:
        assert (
            session.workflows.list(read("tenant-b", "admin-b"), candidate_id=selected).items == []
        )


def test_tasks_require_receipts_and_owner_membership(initialized_state):
    work = create(initialized_state)
    with pytest.raises(ValueError, match="TASK_COMPLETION"):
        WorkTask(task_id="task-1", title="Collect evidence", owner="admin-a", status="done")
    content = work.content.model_copy(deep=True)
    content.tasks = [WorkTask(task_id="task-1", title="Collect evidence", owner="admin-b")]
    with pytest.raises(ContractViolation, match="Owner"):
        save(initialized_state, work, content)


def test_quotes_compare_exact_basis_and_validity():
    quote = SupplierQuote(
        receipt="Customer quotation test",
        currency="COP",
        quantity="10",
        unit="litre",
        total="25000",
        tax_basis="VAT included",
        delivery_basis="Bogota warehouse",
        incoterm="not applicable",
        quoted_on=date(2026, 8, 1),
        valid_until=date(2026, 9, 1),
    )
    shortlist = Shortlist(
        candidates=[
            SupplierAssessment(evidence_id="a", quote=quote),
            SupplierAssessment(
                evidence_id="b", quote=quote.model_copy(update={"total": quote.total * 2})
            ),
        ]
    )
    result = quote_comparison(shortlist, date(2026, 8, 27))
    assert result["comparable"] and result["ranking"][0]["unit_price"] == "2500"
    shortlist.candidates[1].quote.unit = "kg"
    assert not quote_comparison(shortlist, date(2026, 8, 27))["ranking"]
    shortlist.candidates[1].quote.unit = "litre"
    assert "QUOTE_OUTSIDE_VALIDITY" in quote_comparison(shortlist, date(2026, 9, 2))["reasons"]


def test_report_pins_review_and_replays(initialized_state):
    work = create(initialized_state)
    ctx = mutation(key="issue-report-0001")
    with initialized_state.write(ctx) as session:
        with pytest.raises(ContractViolation, match="outcome"):
            session.workflows.request_report(
                work.case_id, IssueWorkReport(expected_revision=1), ctx
            )
    content = work.content.model_copy(deep=True)
    content.decision = WorkDecision(
        disposition="needs_information", rationale="Required source unavailable"
    )
    reviewed = save(initialized_state, work, content)
    with initialized_state.write(ctx) as session:
        report = session.workflows.request_report(
            work.case_id, IssueWorkReport(expected_revision=2), ctx
        )
    assert report.status == "pending"
    with initialized_state.write(ctx) as session:
        assert (
            session.workflows.request_report(
                work.case_id, IssueWorkReport(expected_revision=2), ctx
            )
            == report
        )
    with initialized_state.read(read()) as session:
        stored = session.reports.get_request(report.report_id, read())
        assert stored.parameters["sha256"] == reviewed.sha256
        assert len(session.workflows.reports(work.case_id, read())) == 1


def test_decision_actor_survives_notes_and_hash_tampering_is_rejected(initialized_state):
    from cpdi_contracts import IntegrityFailure

    work = create(initialized_state)
    content = work.content.model_copy(deep=True)
    content.decision = WorkDecision(disposition="needs_information", rationale="Missing source")
    reviewed = save(initialized_state, work, content)
    content = reviewed.content.model_copy(deep=True)
    content.note = "Later note"
    changed = save(initialized_state, reviewed, content, "later-note")
    assert (changed.decision_by, changed.decision_at) == (
        reviewed.decision_by,
        reviewed.decision_at,
    )
    assert changed.decision_by == "admin-a"
    with initialized_state._database.connection() as db:
        db.execute(
            "UPDATE work_revision SET sha256 = ? WHERE case_id = ? AND revision = 3",
            ("f" * 64, work.case_id),
        )
    with initialized_state.read(read()) as session:
        with pytest.raises(IntegrityFailure):
            session.workflows.get(work.case_id, read())


def test_changed_screening_reopens_review_and_deduplicates_followup(initialized_state):
    from cpdi_contracts.workflows import RefreshWorkRequest

    work = create(initialized_state)

    def source(revision):
        payload = {
            "check": {
                "source_id": "OFAC",
                "status": "no_name_candidate",
                "candidates": [],
                "evidence": ["isolated-receipt"],
            }
        }
        return WorkEvidence(
            evidence_id="screen-test",
            kind="screening",
            source_identity="OFAC",
            source_revision=revision,
            observed_at=datetime(2026, 8, 27, tzinfo=UTC),
            complete=True,
            payload=payload,
            sha256=canonical_json_hash(payload),
        )

    def capture(work, revision, key):
        ctx = mutation(key=key)
        with initialized_state.write(ctx) as session:
            return session.workflows.capture_screening(
                work.case_id,
                RefreshWorkRequest(expected_revision=work.revision),
                [source(revision)],
                ctx,
            )

    checked = capture(work, "first", "screen-first")
    content = checked.content.model_copy(deep=True)
    content.decision = WorkDecision(
        disposition="needs_information", rationale="Other policy source missing"
    )
    reviewed = save(initialized_state, checked, content)
    refreshed = capture(reviewed, "second", "screen-second")
    assert refreshed.content.decision.disposition == "pending"
    assert refreshed.reopened_reason == "SOURCE_EVIDENCE_CHANGED"
    assert len(refreshed.content.tasks) == 1
    assert capture(reviewed, "second", "screen-second") == refreshed
    unchanged = capture(refreshed, "second", "screen-unchanged")
    assert len(unchanged.content.tasks) == 1 and unchanged.reopened_reason is None
    with initialized_state.read(read()) as session:
        assert (
            session.workflows.get(
                work.case_id, read(), reviewed.revision
            ).content.decision.disposition
            == "needs_information"
        )


def test_report_execution_lease_serializes_workers(initialized_state):
    work = create(initialized_state)
    content = work.content.model_copy(deep=True)
    content.decision = WorkDecision(disposition="needs_information", rationale="Missing source")
    reviewed = save(initialized_state, work, content)
    ctx = mutation(key="lease-report")
    with initialized_state.write(ctx) as session:
        report = session.workflows.request_report(
            work.case_id, IssueWorkReport(expected_revision=reviewed.revision), ctx
        )
        assert session.workflows.claim_report(report.report_id, "worker-one", ctx)
        assert not session.workflows.claim_report(report.report_id, "worker-two", ctx)
        session.workflows.release_report(report.report_id, "worker-two", ctx)
        assert not session.workflows.claim_report(report.report_id, "worker-two", ctx)
        session.workflows.release_report(report.report_id, "worker-one", ctx)
        assert session.workflows.claim_report(report.report_id, "worker-two", ctx)


def test_commercial_stages_preserve_source_and_require_preceding_stage(initialized_state):
    from cpdi_contracts import CreateCaseRequest
    from cpdi_contracts.workflows import Qualification

    ctx = mutation(key="commercial-create")
    with initialized_state.write(ctx) as session:
        case = session.cases.create(
            CreateCaseRequest(title="Isolated buyer evidence", purpose_code="investigation"), ctx
        )
        request = CreateWorkRequest(
            kind="opportunity",
            title=case.title,
            opportunity_case_id=case.case_id,
            content=body().content,
        )
        work = session.workflows.create(request, [evidence()], ctx)
    original_evidence = work.evidence
    content = work.content.model_copy(deep=True)
    content.qualification = Qualification(
        status="qualified",
        fit_reasons="Customer receipt",
        next_action="Review scope",
        rationale="Explicit reason",
    )
    with pytest.raises(Conflict, match="preceding"):
        save(initialized_state, work, content)
    content.qualification.status = "triage"
    triaged = save(initialized_state, work, content)
    content.qualification.status = "qualified"
    with pytest.raises(ContractViolation, match="citation-bound"):
        save(initialized_state, triaged, content, "commercial-qualify")
    assert triaged.evidence == original_evidence
    with pytest.raises(ValueError, match="WIN_RECEIPT"):
        Qualification(status="won", rationale="Claim without a receipt")


def test_buyer_context_is_bound_to_initial_evidence_and_survives_revisions(initialized_state):
    from cpdi_contracts import CreateCaseRequest
    from cpdi_contracts.opportunities import BuyerCommercialContext

    commercial = BuyerCommercialContext.model_validate(
        {
            "schema_version": "buyer-intent/1",
            "buyer_channel": "public_institutions",
            "buyer_industry": {
                "status": "declared",
                "scheme": "CIIU",
                "version": "isolated-test",
                "code": "0000",
            },
        }
    )
    payload = {
        "intent": {
            "offering_kind": "service",
            "commercial_context": commercial.model_dump(mode="json"),
        }
    }
    observed = evidence().model_copy(
        update={"kind": "procurement", "payload": payload, "sha256": canonical_json_hash(payload)}
    )
    ctx = mutation(key="buyer-context-create")
    with initialized_state.write(ctx) as session:
        case = session.cases.create(
            CreateCaseRequest(title="Isolated buyer context", purpose_code="investigation"), ctx
        )
        request = CreateWorkRequest(
            kind="opportunity",
            title=case.title,
            opportunity_case_id=case.case_id,
            content=body().content,
        )
        with pytest.raises(ContractViolation, match="saved buyer intent"):
            session.workflows.create(request, [observed], ctx)
        request.content.scope.offering_kind = "service"
        request.content.scope.specification = "x" * 5000
        request.content.scope.commercial_context = commercial
        work = session.workflows.create(request, [observed], ctx)
    next_content = work.content.model_copy(deep=True)
    next_content.note = "New private follow-up"
    updated = save(initialized_state, work, next_content, "buyer-context-follow-up")
    assert updated.content.scope.commercial_context == commercial
    assert updated.content.scope.specification == "x" * 5000
    assert updated.evidence == work.evidence
    with initialized_state.read(read()) as session:
        assert session.workflows.get(work.case_id, read(), 1) == work
        assert session.workflows.get(work.case_id, read()) == updated
    next_content.scope.commercial_context.buyer_channel = "households"
    with pytest.raises(ContractViolation, match="another buyer channel"):
        save(initialized_state, updated, next_content, "buyer-context-wrong-channel")
