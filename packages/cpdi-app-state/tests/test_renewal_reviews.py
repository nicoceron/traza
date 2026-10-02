"""Real P05 ownership with synthetic contracts; no source or provider acceptance."""

import sqlite3
from datetime import date, datetime

import pytest
from test_app_state import initialized_state, make_state, mutation, read
from test_opportunities import (
    context as opportunity_context,
    request as opportunity_request,
    snapshot,
)

from cpdi_contracts import (
    Conflict,
    ContractViolation,
    CreateApiClientRequest,
    DependencyUnavailable,
    Forbidden,
    NotFound,
    Unauthorized,
    canonical_json_hash,
)
from cpdi_contracts.opportunities import BuyerSnapshot, observation_id, snapshot_id
from cpdi_contracts.renewal_reviews import (
    ContractIdentity,
    ContractRevalidation,
    RenewalReviewRequest,
    RenewalSelection,
    SaveRenewalReview,
)
from cpdi_contracts.source_operations import CapabilityDecisionCommand
from cpdi_contracts.workflows import (
    CreateWorkRequest,
    IssueWorkReport,
    UpdateWorkRequest,
    WorkContent,
    WorkDecision,
    WorkEvidence,
    WorkScope,
)


def source_proof(row, **changes):
    """The P09/P22 suites own acquisition and raw-artifact replay verification."""
    row = row.model_copy(update=changes)
    row.observation_id = observation_id("jbjy-vk9h", row.source_row_id)
    raw = {
        "schema_version": "contract-revalidation/1",
        "dataset_id": "jbjy-vk9h",
        "identity": ContractIdentity.from_row(row).model_dump(mode="json"),
        "row": row.model_dump(mode="json"),
        "row_sha256": canonical_json_hash(row),
        "source_updated_at": "2026-08-27T12:00:00Z",
        "source_revision": "1787832000",
        "schema_sha256": "b" * 64,
        "query_sha256": "c" * 64,
        "responses": [
            {
                "url": f"https://www.datos.gov.co/{endpoint}/jbjy-vk9h.json",
                "status": 200,
                "retrieved_at": "2026-08-27T12:00:00Z",
                "body_sha256": str(index + 1) * 64,
                "size_bytes": 100,
            }
            for index, endpoint in enumerate(("api/views", "resource", "api/views"))
        ],
    }
    return ContractRevalidation.model_validate(
        {**raw, "proof_id": "cr-" + canonical_json_hash(raw)}
    )


def prepared(state, *, actor="admin-a", stage="contracts"):
    raw = snapshot(stage=stage, count=2).model_dump(mode="json")
    for row in raw["rows"]:
        row.update(
            buyer_identifier="ISOLATED-BUYER-ID",
            reference_date="2026-01-01T00:00:00",
            end_date="2026-09-10T00:00:00",
        )
    raw["projection_sha256"] = canonical_json_hash(raw["rows"])
    source = BuyerSnapshot.model_validate({**raw, "snapshot_id": snapshot_id(raw)})
    intent = opportunity_request(source, observation_ids=[source.rows[0].observation_id])
    context = opportunity_context("renewal-opportunity", principal_id=actor)
    with state.write(context) as session:
        case = session.cases.save_opportunity(intent, source, context)
    context = mutation(principal=actor, key="renewal-work")
    payload = case.model_dump(mode="json")
    with state.write(context) as session:
        work = session.workflows.create(
            CreateWorkRequest(
                kind="opportunity",
                title="Isolated contract review",
                opportunity_case_id=case.case_id,
                content=WorkContent(
                    owner=actor,
                    scope=WorkScope(
                        question="Review a potential renewal, not an open tender",
                        geography="National",
                        as_of=date(2026, 8, 27),
                    ),
                ),
            ),
            [
                WorkEvidence(
                    evidence_id="retained-contracts",
                    kind="procurement",
                    source_identity=source.snapshot_id,
                    source_revision=source.source_revision,
                    observed_at=datetime.fromisoformat(source.observed_at.replace("Z", "+00:00")),
                    complete=True,
                    payload=payload,
                    sha256=canonical_json_hash(payload),
                )
            ],
            context,
        )
    request = RenewalReviewRequest(
        selection=RenewalSelection(
            expected_revision=work.revision,
            work_sha256=work.sha256,
            evidence_id=work.evidence[0].evidence_id,
            evidence_sha256=work.evidence[0].sha256,
            observation_id=source.rows[0].observation_id,
        ),
        planning_date=date(2026, 8, 27),
        horizon_days=30,
    )
    return work, request, source


def command(state, work, request, proof, *, actor="admin-a"):
    context = read(principal=actor)
    with state.read(context) as session:
        preview = session.workflows.renewal_preview(work.case_id, request, proof, context)
    return SaveRenewalReview(
        **request.model_dump(),
        proof_id=proof.proof_id,
        preview_sha256=preview.sha256,
        rationale="Inspect the official contract before any pursuit decision.",
    )


def accept(state, work, body, proof, *, actor="admin-a", key="renewal-accept"):
    context = mutation(principal=actor, key=key)
    with state.write(context) as session:
        return session.workflows.review_renewal(work.case_id, body, proof, context)


def business_rows(state):
    # Closed fixture table names; preserve payloads, receipts and audit, not only counts.
    with state._database.connection() as db:
        return {
            table: [tuple(row) for row in db.execute("SELECT * FROM " + table)]  # noqa: S608
            for table in (
                "cases_case",
                "work_revision",
                "work_operation",
                "audit_audit_event",
                "review_queue_projection",
                "review_queue_task",
            )
        }


def test_exact_review_restart_and_replay_before_stale_head(tmp_path):
    state = initialized_state(tmp_path)
    first, request, source = prepared(state)
    proof = source_proof(source.rows[0])
    body = command(state, first, request, proof)
    accepted = accept(state, first, body, proof)
    review = accepted.content.renewal_reviews[0]
    assert accepted.evidence == first.evidence
    assert accepted.revision == 2 and accepted.previous_sha256 == first.sha256
    assert review.preview.request.selection.work_sha256 == first.sha256
    assert review.preview.proof == proof
    assert review.preview.evaluation.outcome == "review_potential_renewal"
    assert review.preview.evaluation.days_to_published_end == 14
    assert review.preview.evaluation.opening == "not_established"
    assert review.preview.evaluation.renewal == "unconfirmed"
    assert accepted.content.decision.disposition == "pending"
    context = mutation(key="later-note")
    with state.write(context) as session:
        later = session.workflows.update(
            first.case_id,
            UpdateWorkRequest(
                expected_revision=2,
                content=accepted.content.model_copy(update={"note": "Later independent note"}),
            ),
            context,
        )
    reopened = make_state(tmp_path)
    assert accept(reopened, first, body, None) == accepted
    with reopened.read(read()) as session:
        assert session.workflows.get(first.case_id, read(), 1) == first
        assert session.workflows.get(first.case_id, read(), 2) == accepted
        assert session.workflows.get(first.case_id, read()) == later
        assert session.audit.verify_chain("tenant-a").status == "pass"
    with pytest.raises(Conflict):
        accept(reopened, first, body, proof, key="new-stale-command")
    with pytest.raises(Conflict):
        accept(reopened, first, body.model_copy(update={"rationale": "Changed intent"}), proof)


@pytest.mark.parametrize("field", ["source_row_id", "record_id", "buyer_identifier", "buyer_name"])
def test_consistently_rehashed_foreign_identity_is_refused(tmp_path, field):
    state = initialized_state(tmp_path)
    work, request, source = prepared(state)
    proof = source_proof(source.rows[0], **{field: "different-identity"})
    with state.read(read()) as session:
        with pytest.raises(ContractViolation) as error:
            session.workflows.renewal_preview(work.case_id, request, proof, read())
    assert error.value.to_error_detail().code == "RENEWAL_IDENTITY_UNRESOLVED"


@pytest.mark.parametrize("field", ["work_sha256", "evidence_sha256", "observation_id"])
def test_exact_saved_selection_is_required(tmp_path, field):
    state = initialized_state(tmp_path)
    work, request, source = prepared(state)
    value = source.rows[1].observation_id if field == "observation_id" else "f" * 64
    changed = request.model_copy(
        update={"selection": request.selection.model_copy(update={field: value})}
    )
    with state.read(read()) as session:
        with pytest.raises((ContractViolation, Conflict)):
            session.workflows.renewal_identity(work.case_id, changed, read())


@pytest.mark.parametrize("stage", ["plans", "processes"])
def test_other_procurement_stages_cannot_enter_renewal_rule(tmp_path, stage):
    state = initialized_state(tmp_path)
    work, request, _source = prepared(state, stage=stage)
    with state.read(read()) as session:
        with pytest.raises(ContractViolation) as error:
            session.workflows.renewal_identity(work.case_id, request, read())
    assert error.value.to_error_detail().code == "RENEWAL_SELECTION_INVALID"


def test_current_actor_and_tenant_protect_retained_receipt(tmp_path):
    state = initialized_state(tmp_path)
    admin = mutation(key="issue-renewal-actor")
    with state.write(admin) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Renewal test", roles=["analyst"]
            ),
            admin,
        )
    actor = issued.client.api_client_id
    work, request, source = prepared(state, actor=actor)
    proof = source_proof(source.rows[0])
    body = command(state, work, request, proof, actor=actor)
    accepted = accept(state, work, body, proof, actor=actor)
    with pytest.raises(Conflict):
        accept(state, work, body, None)
    foreign = read("tenant-b", "admin-b")
    with state.read(foreign) as session:
        with pytest.raises((NotFound, Forbidden)):
            session.workflows.get(work.case_id, foreign, accepted.revision)
    revoke = mutation(key="revoke-renewal-actor")
    with state.write(revoke) as session:
        session.principals.revoke_api_client(actor, revoke)
    with pytest.raises((Unauthorized, Forbidden)):
        accept(state, work, body, None, actor=actor)


def test_source_withdrawal_after_preview_prevents_new_append(tmp_path):
    state = initialized_state(tmp_path)
    work, request, source = prepared(state)
    proof = source_proof(source.rows[0])
    body = command(state, work, request, proof)
    context = mutation(key="withdraw-renewal-source")
    with state.write(context) as session:
        session.source_operations.decide(
            "buyer_discovery",
            CapabilityDecisionCommand(
                action="withdraw", reason="Isolated source test", customer_message="Unavailable"
            ),
            context,
            gates=[],
            index_sha256="a" * 64,
        )
    with pytest.raises(DependencyUnavailable):
        accept(state, work, body, proof)
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read()) == work


@pytest.mark.parametrize("change", ["preview_sha256", "proof_id", "proof_row"])
def test_save_cannot_substitute_a_reviewed_proof(tmp_path, change):
    state = initialized_state(tmp_path)
    work, request, source = prepared(state)
    proof = source_proof(source.rows[0])
    body = command(state, work, request, proof)
    if change == "proof_row":
        proof = source_proof(source.rows[0], end_date="2027-09-10T00:00:00")
    else:
        value = "cr-" + "f" * 64 if change == "proof_id" else "f" * 64
        body = body.model_copy(update={change: value})
    with pytest.raises(Conflict) as error:
        accept(state, work, body, proof)
    assert error.value.to_error_detail().code == "RENEWAL_PREVIEW_CHANGED"
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read()) == work


def test_audit_failure_rolls_back_append_receipt_and_projection(tmp_path):
    state = initialized_state(tmp_path)
    work, request, source = prepared(state)
    proof = source_proof(source.rows[0])
    body = command(state, work, request, proof)
    before = business_rows(state)
    with state._database.connection() as db:
        db.execute(
            "CREATE TRIGGER fail_renewal_audit BEFORE INSERT ON audit_audit_event "
            "BEGIN SELECT RAISE(ABORT,'isolated renewal audit failure'); END"
        )
    context = mutation(key="renewal-accept")
    # Catch inside the outer transaction to verify the command's own savepoint.
    with state.write(context) as session:
        with pytest.raises(sqlite3.IntegrityError):
            session.workflows.review_renewal(work.case_id, body, proof, context)
    assert business_rows(state) == before
    with state._database.connection() as db:
        db.execute("DROP TRIGGER fail_renewal_audit")
    assert accept(state, work, body, proof).revision == 2


def test_generic_edits_cannot_manufacture_remove_or_change_review(tmp_path):
    state = initialized_state(tmp_path)
    work, request, source = prepared(state)
    assert "renewal_reviews" not in work.content.model_dump(mode="json")
    proof = source_proof(source.rows[0])
    accepted = accept(state, work, command(state, work, request, proof), proof)
    changed = accepted.content.renewal_reviews[0].model_copy(update={"rationale": "Tampered"})
    for index, reviews in enumerate(([], [changed])):
        content = accepted.content.model_copy(update={"renewal_reviews": reviews})
        context = mutation(key=f"generic-renewal-{index}")
        with state.write(context) as session:
            with pytest.raises(ContractViolation):
                session.workflows.update(
                    work.case_id, UpdateWorkRequest(expected_revision=2, content=content), context
                )
    context = mutation(key="manufactured-renewal")
    with state.write(context) as session:
        with pytest.raises(ContractViolation) as error:
            session.workflows.create(
                CreateWorkRequest(kind="market", title="Manufacture", content=accepted.content),
                [],
                context,
            )
    assert error.value.to_error_detail().code == "RENEWAL_COMMAND_REQUIRED"


def test_existing_report_request_keeps_exact_reviewed_work(tmp_path):
    state = initialized_state(tmp_path)
    work, request, source = prepared(state)
    proof = source_proof(source.rows[0])
    accepted = accept(state, work, command(state, work, request, proof), proof)
    context = mutation(key="record-renewal-decision")
    content = accepted.content.model_copy(deep=True)
    content.decision = WorkDecision(
        disposition="needs_information", rationale="No open tender proven"
    )
    with state.write(context) as session:
        decided = session.workflows.update(
            work.case_id, UpdateWorkRequest(expected_revision=2, content=content), context
        )
    context = mutation(key="issue-renewal-report")
    with state.write(context) as session:
        report = session.workflows.request_report(
            work.case_id, IssueWorkReport(expected_revision=decided.revision), context
        )
    next_request = request.model_copy(
        update={
            "selection": request.selection.model_copy(
                update={"expected_revision": decided.revision, "work_sha256": decided.sha256}
            ),
        }
    )
    changed_proof = source_proof(source.rows[0], end_date="2027-09-10T00:00:00")
    latest = accept(
        state,
        decided,
        command(state, decided, next_request, changed_proof),
        changed_proof,
        key="another-renewal-review",
    )
    assert latest.content.renewal_reviews[0].preview.evaluation.outcome == "outside_planning_window"
    assert latest.content.decision.disposition == "pending"
    with state.read(read()) as session:
        retained = session.reports.get_request(report.report_id, read())
        assert retained.parameters["sha256"] == decided.sha256
        assert session.workflows.get(work.case_id, read(), decided.revision) == decided
