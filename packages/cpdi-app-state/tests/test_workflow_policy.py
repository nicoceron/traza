"""Published policy cannot be weakened through ordinary case editing."""

from datetime import timedelta

import pytest
from test_app_state import NOW, initialized_state, mutation, read
from test_policies import create as create_policy, publish
from test_workflows import create as create_work, save

from cpdi_contracts import Conflict, ContractViolation, canonical_json_hash
from cpdi_contracts.policy import ApplyPolicyRequest
from cpdi_contracts.workflow_policy import policy_binding, policy_gaps
from cpdi_contracts.workflows import RefreshWorkRequest, WorkEvidence


def prepared(tmp_path):
    state = initialized_state(tmp_path)
    work = create_work(state)
    policy = publish(state, create_policy(state))
    body = ApplyPolicyRequest(
        expected_revision=work.revision,
        policy_id=policy.policy_id,
        policy_revision=policy.revision,
        policy_sha256=policy.sha256,
    )
    context = mutation(key="apply-test-policy")
    with state.write(context) as session:
        applied = session.workflows.apply_policy(work.case_id, body, context)
    return state, work, policy, applied, body


def test_policy_application_is_atomic_replayable_and_keeps_history(tmp_path):
    state, old, policy, applied, body = prepared(tmp_path)
    assert applied.content.scope.policy_version == policy_binding(policy)
    assert applied.reopened_reason == "PUBLISHED_POLICY_APPLIED"
    assert applied.evidence[-1].payload == policy.model_dump(mode="json")
    context = mutation(key="apply-test-policy")
    with state.write(context) as session:
        assert session.workflows.apply_policy(old.case_id, body, context) == applied
    context = mutation(key="apply-stale-test")
    with state.write(context) as session:
        with pytest.raises(Conflict):
            session.workflows.apply_policy(old.case_id, body, context)
    with state.read(read()) as session:
        assert session.workflows.get(old.case_id, read(), 1) == old
        assert session.workflows.get(old.case_id, read()) == applied
        assert session.audit.verify_chain("tenant-a").status == "pass"


@pytest.mark.parametrize(
    "tamper", ["required", "remove", "version", "name", "jurisdiction", "not_applicable"]
)
def test_case_edits_cannot_bypass_published_checks(tmp_path, tamper):
    state, _, _, work, _ = prepared(tmp_path)
    content = work.content.model_copy(deep=True)
    if tamper == "required":
        content.checks[0].required = False
    elif tamper == "remove":
        content.checks = []
    elif tamper == "not_applicable":
        content.checks[0].outcome = "not_applicable"
    elif tamper == "jurisdiction":
        content.scope.jurisdiction = "Elsewhere"
    else:
        setattr(content.scope, "policy_" + tamper, "Changed outside policy command")
    with pytest.raises(ContractViolation):
        save(state, work, content)
    with state.read(read()) as session:
        assert session.workflows.get(work.case_id, read()) == work


def test_refresh_preserves_required_policy_and_freshness_is_not_editable(tmp_path):
    state, _, _, work, _ = prepared(tmp_path)
    payload = {
        "check": {
            "source_id": "OFAC_SDN",
            "status": "no_name_candidate",
            "candidates": [],
            "evidence": ["test"],
        }
    }
    evidence = WorkEvidence(
        evidence_id="screening-test",
        kind="screening",
        source_identity="test-source",
        source_revision="test-list-version",
        observed_at=NOW,
        complete=True,
        payload=payload,
        sha256=canonical_json_hash(payload),
    )
    context = mutation(key="policy-refresh-test")
    with state.write(context) as session:
        refreshed = session.workflows.capture_screening(
            work.case_id, RefreshWorkRequest(expected_revision=work.revision), [evidence], context
        )
    check = refreshed.content.checks[0]
    assert check.required and check.label == "Test list check"
    assert policy_gaps(refreshed.content, refreshed.evidence, NOW + timedelta(hours=23)) == []
    check.valid_until = (NOW + timedelta(days=365)).date()
    assert policy_gaps(refreshed.content, refreshed.evidence, NOW + timedelta(hours=25)) == [
        "POLICY_EVIDENCE_REQUIRED:source-OFAC_SDN"
    ]
    check.evidence_ids = [next(e.evidence_id for e in refreshed.evidence if e.kind == "directory")]
    assert policy_gaps(refreshed.content, refreshed.evidence, NOW + timedelta(hours=1))
