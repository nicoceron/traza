"""Exact retained revision impact; all work remains in isolated temporary state."""

import pytest
from test_app_state import initialized_state, mutation, read
from test_source_operations import decide, principal, review
from test_workflows import body, evidence

from cpdi_contracts import (
    ContractViolation,
    Forbidden,
    IntegrityFailure,
    NotFound,
    canonical_json_hash,
)
from cpdi_contracts.workflows import (
    IssueWorkReport,
    RefreshWorkRequest,
    UpdateWorkRequest,
    WorkDecision,
    WorkEvidence,
)


@pytest.fixture
def state(tmp_path):
    return initialized_state(tmp_path)


def create(state):
    ctx = mutation(key="impact-retained-create")
    unbound = evidence().model_copy(update={"evidence_id": "unbound-context", "kind": "market"})
    with state.write(ctx) as session:
        return session.workflows.create(body(), [evidence(), unbound], ctx)


def add_screening(state, work):
    payload = {
        "check": {
            "source_id": "OFAC_SDN",
            "status": "unavailable",
            "candidates": [],
            "evidence": [],
        }
    }
    observed = WorkEvidence(
        evidence_id="screening-isolated",
        kind="screening",
        source_identity="isolated-source",
        source_revision="isolated-revision",
        observed_at=work.updated_at,
        complete=False,
        payload=payload,
        sha256=canonical_json_hash(payload),
    )
    ctx = mutation(key="impact-screening-add")
    with state.write(ctx) as session:
        return session.workflows.capture_screening(
            work.case_id, RefreshWorkRequest(expected_revision=work.revision), [observed], ctx
        )


def impact(state, work, context=None, revision=None):
    context = context or read()
    with state.read(context) as session:
        return session.source_operations.workflow_impact(
            work.case_id, context, revision=revision if revision is not None else work.revision
        )


def test_historic_revision_uses_its_own_evidence_not_the_newer_head(state):
    first = create(state)
    later = add_screening(state, first)
    decide(state, "quarantine", "impact-retained-quarantine")
    old = impact(state, first)
    new = impact(state, later)
    assert (old.tenant_id, old.case_id, old.revision, old.work_sha256) == (
        first.tenant_id,
        first.case_id,
        first.revision,
        first.sha256,
    )
    assert old.checked_at.tzinfo is not None
    assert [
        (item.capability_id, item.evidence_ids, item.serving_state) for item in old.capabilities
    ] == [("company_directory", ["source-one"], "active")]
    assert old.unassessed_evidence_ids == ["unbound-context"]
    assert {item.capability_id: item.serving_state for item in new.capabilities} == {
        "organization_screening": "quarantined",
        "company_directory": "active",
    }
    assert new.work_sha256 == later.sha256 and new.revision == 2
    with pytest.raises(NotFound):
        impact(state, first, revision=999)


def test_meaning_blocks_and_withdrawal_are_current_annotations_without_rewriting_reports(state):
    work = add_screening(state, create(state))
    content = work.content.model_copy(deep=True)
    content.decision = WorkDecision(
        disposition="needs_information", rationale="Isolated unavailable source"
    )
    ctx = mutation(key="impact-report-review")
    with state.write(ctx) as session:
        issued = session.workflows.update(
            work.case_id, UpdateWorkRequest(expected_revision=2, content=content), ctx
        )
    ctx = mutation(key="impact-report-request")
    with state.write(ctx) as session:
        report = session.workflows.request_report(
            work.case_id, IssueWorkReport(expected_revision=issued.revision), ctx
        )
    with state.read(read()) as session:
        before = session.reports.get_request(report.report_id, read()).model_dump(mode="json")
    review(state, "reject", "impact-meaning-reject")
    checked = impact(state, issued)
    flagged = next(
        item for item in checked.capabilities if item.capability_id == "organization_screening"
    )
    assert flagged.serving_state == "blocked_by_meaning_review" and flagged.customer_message
    decide(state, "withdraw", "impact-withdraw")
    assert (
        next(
            item
            for item in impact(state, issued).capabilities
            if item.capability_id == "organization_screening"
        ).serving_state
        == "withdrawn"
    )
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read(), issued.revision) == issued
        assert (
            session.reports.get_request(report.report_id, read()).model_dump(mode="json") == before
        )


def test_foreign_tenant_and_steward_cannot_read_workflow_impact(state):
    work = create(state)
    with pytest.raises(NotFound):
        impact(state, work, read("tenant-b", "admin-b"))
    steward = principal(state, "data_steward", "impact-steward")
    with pytest.raises(Forbidden):
        impact(state, work, read(principal=steward))


@pytest.mark.parametrize("revision", [0, -1, True, "1"])
def test_implicit_or_invalid_revision_cannot_become_head(state, revision):
    with pytest.raises(ContractViolation, match="Exact revision"):
        impact(state, create(state), revision=revision)


def test_corrupt_retained_revision_never_yields_operationally_unaffected(state):
    work = create(state)
    with state._database.connection() as db:
        db.execute("UPDATE work_revision SET sha256=? WHERE case_id=?", ("f" * 64, work.case_id))
    with pytest.raises(IntegrityFailure):
        impact(state, work)
