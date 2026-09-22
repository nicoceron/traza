"""Negative policy integration regressions against real isolated P05 state."""

from datetime import timedelta

import pytest
from test_app_state import NOW, mutation, read
from test_policies import content as policy_content, publish
from test_workflow_policy import prepared
from test_workflows import save

from cpdi_app_state.workflow_review import material_preparers
from cpdi_contracts import ContractViolation, CreateApiClientRequest, Forbidden, canonical_json_hash
from cpdi_contracts.policy import ApplyPolicyRequest, UpdatePolicyDraft
from cpdi_contracts.workflow_policy import policy_gaps
from cpdi_contracts.workflows import (
    RefreshWorkRequest,
    UpdateWorkRequest,
    WorkDecision,
    WorkEvidence,
)


def observation(*, status="no_name_candidate", complete=True, observed_at=NOW):
    payload = {
        "check": {
            "source_id": "OFAC_SDN",
            "status": status,
            "candidates": [],
            "evidence": ["isolated-source"],
        }
    }
    return WorkEvidence(
        evidence_id="screening-policy-regression",
        kind="screening",
        source_identity="test-only:OFAC_SDN",
        source_revision="unchanged-source-version",
        observed_at=observed_at,
        complete=complete,
        payload=payload,
        sha256=canonical_json_hash(payload),
    )


def refresh(state, work, evidence=None, key="refresh-policy-regression"):
    context = mutation(key=key)
    with state.write(context) as session:
        return session.workflows.capture_screening(
            work.case_id,
            RefreshWorkRequest(expected_revision=work.revision),
            [evidence or observation()],
            context,
        )


def test_new_policy_same_source_revision_populates_reset_checks(tmp_path):
    state, _, policy, applied, _ = prepared(tmp_path)
    first = refresh(state, applied)
    context = mutation(key="edit-policy-regression")
    with state.write(context) as session:
        draft = session.policies.draft(
            policy.policy_id,
            UpdatePolicyDraft(
                expected_revision=policy.revision,
                content=policy_content(change_reason="New test version"),
            ),
            context,
        )
    newer = publish(state, draft, key="publish-new-policy-regression")
    context = mutation(key="apply-new-policy-regression")
    with state.write(context) as session:
        reapplied = session.workflows.apply_policy(
            first.case_id,
            ApplyPolicyRequest(
                expected_revision=first.revision,
                policy_id=newer.policy_id,
                policy_revision=newer.revision,
                policy_sha256=newer.sha256,
            ),
            context,
        )
    assert reapplied.content.checks[0].execution == "not_requested"
    second = refresh(state, reapplied, key="refresh-unchanged-policy-regression")
    assert second.content.checks[0].execution == "succeeded"
    assert second.content.checks[0].evidence_ids == [observation().evidence_id]
    assert second.content.checks[0].review == "unreviewed"


@pytest.mark.parametrize("hours", [-1, 24, 25])
def test_policy_freshness_rejects_future_exact_expiry_and_expired_observations(tmp_path, hours):
    state, _, _, work, _ = prepared(tmp_path)
    refreshed = refresh(state, work)
    assert policy_gaps(refreshed.content, refreshed.evidence, NOW + timedelta(hours=hours)) == [
        "POLICY_EVIDENCE_REQUIRED:source-OFAC_SDN"
    ]


@pytest.mark.parametrize("tamper", ["outcome", "execution", "foreign_source"])
def test_source_outcome_cannot_be_rewritten_by_reviewer(tmp_path, tamper):
    state, _, _, applied, _ = prepared(tmp_path)
    work = refresh(state, applied)
    content = work.content.model_copy(deep=True)
    if tamper == "outcome":
        content.checks[0].outcome = "candidate_finding"
    elif tamper == "execution":
        content.checks[0].execution = "partial"
        content.checks[0].outcome = "candidate_finding"
    else:
        content.checks[0].evidence_ids = [work.evidence[0].evidence_id]
    with pytest.raises(ContractViolation):
        save(state, work, content)


def make_reviewer(state):
    context = mutation(key="new-independent-reviewer")
    with state.write(context) as session:
        return session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Isolated test reviewer", roles=["reviewer"]
            ),
            context,
        ).client.api_client_id


def review_content(work):
    content = work.content.model_copy(deep=True)
    content.scope.relationship = "Supplier"
    content.scope.activity = "Isolated test service"
    check = content.checks[0]
    check.identity = "corroborated"
    check.review = "accepted"
    check.receipt = "Isolated retained test receipt"
    check.rationale = "Test source name assessed independently"
    check.valid_until = (NOW + timedelta(days=1)).date()
    return content


def test_preparer_cannot_approve_after_another_actor_saves_a_note(tmp_path):
    state, _, _, applied, _ = prepared(tmp_path)
    work = refresh(state, applied)
    scope = work.content.model_copy(deep=True)
    scope.scope.relationship = "Supplier"
    scope.scope.activity = "Isolated test service"
    work = save(state, work, scope, key="prepare-review-context")
    reviewer = make_reviewer(state)
    context = mutation(principal=reviewer, key="reviewer-prepared-checks")
    with state.write(context) as session:
        prepared_work = session.workflows.update(
            work.case_id,
            UpdateWorkRequest(expected_revision=work.revision, content=review_content(work)),
            context,
        )
    content = prepared_work.content.model_copy(deep=True)
    content.note = "An administrative note does not erase the check preparer."
    after_note = save(state, prepared_work, content, key="admin-note-after-review")
    with state.read(read()) as session:
        assert material_preparers(session.workflows._r, after_note) == {"admin-a", reviewer}
    content.decision = WorkDecision(
        disposition="approved", rationale="Isolated attempted self review"
    )
    context = mutation(principal=reviewer, key="reviewer-approval-after-note")
    with state.write(context) as session:
        with pytest.raises(Forbidden, match="separate reviewer"):
            session.workflows.update(
                work.case_id,
                UpdateWorkRequest(expected_revision=after_note.revision, content=content),
                context,
            )


def test_independence_history_bound_fails_closed(tmp_path, monkeypatch):
    from cpdi_app_state import workflow_review

    state, _, _, work, _ = prepared(tmp_path)
    first = work.content.model_copy(deep=True)
    first.note = "First test note"
    work = save(state, work, first, "history-note-1")
    first.note = "Second test note"
    work = save(state, work, first, "history-note-2")
    monkeypatch.setattr(workflow_review, "MAX_REVIEW_HISTORY", 2)
    with state.read(read()) as session:
        with pytest.raises(ContractViolation, match="bounded independence"):
            material_preparers(session.workflows._r, work)


@pytest.mark.parametrize("change_material", [False, True])
def test_independent_reviewer_may_approve_but_cannot_prepare_in_same_command(
    tmp_path, change_material
):
    state, _, _, applied, _ = prepared(tmp_path)
    work = refresh(state, applied)
    scope = work.content.model_copy(deep=True)
    scope.scope.relationship = "Supplier"
    scope.scope.activity = "Isolated test service"
    work = save(state, work, scope, key="prepare-review-context")
    work = save(state, work, review_content(work), key="admin-prepared-source-review")
    reviewer = make_reviewer(state)
    content = work.content.model_copy(deep=True)
    content.decision = WorkDecision(disposition="approved", rationale="Independent test decision")
    if change_material:
        content.checks[0].rationale = "Changed during approval"
    context = mutation(principal=reviewer, key="independent-final-approval")
    with state.write(context) as session:
        request = UpdateWorkRequest(expected_revision=work.revision, content=content)
        if change_material:
            with pytest.raises(Forbidden, match="separate reviewer"):
                session.workflows.update(work.case_id, request, context)
        else:
            approved = session.workflows.update(work.case_id, request, context)
            assert approved.content.decision.disposition == "approved"


def test_policy_application_rejects_jurisdiction_mismatch_without_changing_case(tmp_path):
    state, _, policy, work, _ = prepared(tmp_path)
    context = mutation(key="foreign-jurisdiction-policy")
    with state.write(context) as session:
        draft = session.policies.draft(
            policy.policy_id,
            UpdatePolicyDraft(
                expected_revision=policy.revision,
                content=policy_content(jurisdiction="Another jurisdiction"),
            ),
            context,
        )
    foreign = publish(state, draft, key="publish-foreign-policy")
    context = mutation(key="apply-foreign-policy")
    with state.write(context) as session:
        with pytest.raises(ContractViolation, match="jurisdiction"):
            session.workflows.apply_policy(
                work.case_id,
                ApplyPolicyRequest(
                    expected_revision=work.revision,
                    policy_id=foreign.policy_id,
                    policy_revision=foreign.revision,
                    policy_sha256=foreign.sha256,
                ),
                context,
            )
        assert session.workflows.get(work.case_id, context) == work
