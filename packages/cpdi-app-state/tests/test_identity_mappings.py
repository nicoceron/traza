"""Identity review uses immutable observations and isolated tenant state only."""

import sqlite3
from datetime import timedelta

import pytest
from test_app_state import NOW, initialized_state, make_state, mutation, read
from test_workflows import body

from cpdi_app_state.identity_mappings import IdentityMappingRepository
from cpdi_app_state.workflow_identity import WorkflowDirectoryRepository
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    CreateApiClientRequest,
    Forbidden,
    NotFound,
    canonical_json_hash,
)
from cpdi_contracts.identity_mapping import (
    CreateIdentityMapping,
    ObservationPointer,
    ReplaceIdentityObservations,
    ReviewIdentityMapping,
)
from cpdi_contracts.lifecycle import LifecycleCommand
from cpdi_contracts.policy import ApplyPolicyRequest
from cpdi_contracts.workflows import (
    RefreshWorkRequest,
    UpdateWorkRequest,
    WorkDecision,
    WorkEvidence,
)


def repository(session):
    return IdentityMappingRepository(session.workflows._r)


def evidence(symbol="a", revision="test-v1", *, complete=True):
    candidate = "company-candidate-" + symbol * 64
    payload = {
        "candidate_id": candidate,
        "name": "Isolated test company " + symbol,
        "revision_id": revision,
        "identifier_scheme": "NIT_CO_BASE",
        "identifier_masked": "******123",
        "source_ids": ["test-only:directory"],
        "source_revision_ids": [revision],
        "evidence_page_sha256": ["e" * 64],
        "literal_name_conflict": True,
        "check_digit_status": "not_declared_by_source",
        "identity_status": "source_observation_not_canonical",
    }
    return WorkEvidence(
        evidence_id="test-source-" + symbol,
        kind="directory",
        source_identity=candidate,
        source_revision=revision,
        observed_at=NOW,
        complete=complete,
        payload=payload,
        sha256=canonical_json_hash(payload),
    )


def work(state, symbol="a", tenant="tenant-a", principal="admin-a", *, complete=True):
    context = mutation(tenant, principal, "identity-work-" + symbol)
    request = body()
    request.content.owner = principal
    with state.write(context) as session:
        return session.workflows.create(request, [evidence(symbol, complete=complete)], context)


def pointer(work):
    observed = next(item for item in work.evidence if item.kind == "directory")
    return ObservationPointer(
        case_id=work.case_id,
        work_revision=work.revision,
        work_sha256=work.sha256,
        evidence_id=observed.evidence_id,
        evidence_sha256=observed.sha256,
    )


def prepared(tmp_path, *, complete=True):
    state = initialized_state(tmp_path)
    subject, source = work(state), work(state, "b", complete=complete)
    request = CreateIdentityMapping(
        subject=pointer(subject),
        source=pointer(source),
        purpose="Supplier identity review",
        rationale="Compare two retained source observations",
    )
    context = mutation(key="create-identity-mapping")
    with state.write(context) as session:
        mapping = repository(session).create(request, context)
    return state, subject, source, request, mapping


def review(state, mapping, decision="accepted", key="identity-review", principal="admin-a"):
    context = mutation(principal=principal, key=key)
    request = ReviewIdentityMapping(
        expected_revision=mapping.revision,
        expected_sha256=mapping.sha256,
        decision=decision,
        rationale="Human review of these exact retained test observations",
    )
    with state.write(context) as session:
        return repository(session).review(mapping.mapping_id, request, context)


def test_identity_review_is_private_assertion_with_immutable_history_restart_and_audit(tmp_path):
    state, subject, source, request, mapping = prepared(tmp_path)
    accepted = review(state, mapping)
    disputed = review(state, accepted, "disputed", "identity-dispute")
    restarted = make_state(tmp_path)
    restarted.initialize()
    with restarted.read(read()) as session:
        history = repository(session).history(mapping.mapping_id, read()).items
        assert [row.status for row in history] == ["disputed", "accepted", "unresolved"]
        assert history[0] == disputed
        assert history[1].source.evidence == source.evidence[0]
        assert all(not row.canonical_merge and not row.official_verification for row in history)
        assert session.workflows.get(subject.case_id, read()) == subject
        assert session.audit.verify_chain("tenant-a").status == "pass"
    context = mutation(key="create-identity-mapping")
    with state.write(context) as session:
        assert repository(session).create(request, context) == mapping
    assert review(state, mapping) == accepted


def test_identity_commands_reject_reused_intent_stale_revision_and_false_hash(tmp_path):
    state, _, _, request, mapping = prepared(tmp_path)
    context = mutation(key="create-identity-mapping")
    changed = request.model_copy(update={"rationale": "Different assertion"})
    with state.write(context) as session:
        with pytest.raises(Conflict):
            repository(session).create(changed, context)
    reviewed = review(state, mapping)
    with pytest.raises(Conflict):
        review(state, mapping, "rejected", "stale-identity-review")
    context = mutation(key="wrong-identity-hash")
    with state.write(context) as session:
        with pytest.raises(Conflict):
            repository(session).review(
                mapping.mapping_id,
                ReviewIdentityMapping(
                    expected_revision=reviewed.revision,
                    expected_sha256="0" * 64,
                    decision="accepted",
                    rationale="Wrong expected hash",
                ),
                context,
            )
        assert repository(session).get(mapping.mapping_id, context) == reviewed


def test_identity_cross_tenant_and_foreign_evidence_pointers_are_rejected(tmp_path):
    state, _, _, request, mapping = prepared(tmp_path)
    foreign = work(state, "c", "tenant-b", "admin-b")
    changed = request.model_copy(update={"source": pointer(foreign)})
    context = mutation(key="foreign-identity-source")
    with state.write(context) as session:
        with pytest.raises(NotFound):
            repository(session).create(changed, context)
    with state.read(read("tenant-b", "admin-b")) as session:
        with pytest.raises(NotFound):
            repository(session).get(mapping.mapping_id, read("tenant-b", "admin-b"))
    invalid = request.model_copy(deep=True)
    invalid.source.evidence_sha256 = "0" * 64
    context = mutation(key="wrong-evidence-pointer")
    with state.write(context) as session:
        with pytest.raises(Conflict, match="evidence differs"):
            repository(session).create(invalid, context)


def test_analyst_can_propose_but_cannot_adjudicate_and_receipt_is_actor_bound(tmp_path):
    state, _, _, _, mapping = prepared(tmp_path)
    context = mutation(key="identity-analyst")
    with state.write(context) as session:
        analyst = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Test analyst", roles=["analyst"]
            ),
            context,
        ).client.api_client_id
    with pytest.raises(Forbidden):
        review(state, mapping, principal=analyst)
    with state.read(read(principal=analyst)) as session:
        with pytest.raises(Conflict):
            repository(session).operation(
                "create-identity-mapping", "0" * 64, read(principal=analyst)
            )


def test_multiple_accepted_targets_are_visible_conflicts_not_a_merge(tmp_path):
    state, _, source, _, mapping = prepared(tmp_path)
    first = review(state, mapping)
    second_subject = work(state, "c")
    request = CreateIdentityMapping(
        subject=pointer(second_subject),
        source=pointer(source),
        purpose="Separate subject review",
        rationale="Keep competing hypothesis visible",
    )
    context = mutation(key="competing-identity-mapping")
    with state.write(context) as session:
        second = repository(session).create(request, context)
    second = review(state, second, key="accept-competing-mapping")
    with state.read(read()) as session:
        assert [
            item.record for item in repository(session).conflicts(first.mapping_id, read()).items
        ] == [second]
        assert repository(session).get(first.mapping_id, read()).status == "accepted"
        assert repository(session).list(second_subject.case_id, read()).items[0].record == second


def test_partial_observation_never_becomes_accepted_identity(tmp_path):
    state, _, _, _, mapping = prepared(tmp_path, complete=False)
    with pytest.raises(Conflict, match="current complete"):
        review(state, mapping)
    assert review(state, mapping, "disputed", "partial-dispute").status == "disputed"


def test_mapping_cannot_rebind_to_a_different_subject_or_same_observation(tmp_path):
    state, _, _, request, mapping = prepared(tmp_path)
    different = work(state, "c")
    context = mutation(key="replace-identity-subject")
    with state.write(context) as session:
        with pytest.raises(ContractViolation, match="Different subjects"):
            repository(session).replace(
                mapping.mapping_id,
                ReplaceIdentityObservations(
                    **{**request.model_dump(), "subject": pointer(different)},
                    expected_revision=mapping.revision,
                    expected_sha256=mapping.sha256,
                ),
                context,
            )
        with pytest.raises(ContractViolation, match="distinct source"):
            repository(session).create(
                request.model_copy(update={"source": request.subject}), context
            )


def test_lifecycle_restriction_applies_to_read_history_and_operation_replay(tmp_path):
    state, _, source, request, mapping = prepared(tmp_path)
    context = mutation(key="restrict-identity-source")
    with state.write(context) as session:
        session.lifecycle.update(
            source.case_id,
            LifecycleCommand(
                expected_version=0,
                access="restricted",
                retain_until=None,
                reason="Test source-case restriction",
            ),
            context,
        )
    with state.read(read()) as session:
        with pytest.raises(NotFound):
            repository(session).get(mapping.mapping_id, read())
    context = mutation(key="create-identity-mapping")
    with state.write(context) as session:
        with pytest.raises(NotFound):
            repository(session).create(request, context)


def test_identity_mapping_sql_history_is_immutable(tmp_path):
    state, _, _, _, _ = prepared(tmp_path)
    context = mutation(key="tamper-identity-mapping")
    with state.write(context) as session:
        for sql in (
            "DELETE FROM identity_mapping_revision",
            "UPDATE identity_mapping_revision SET status='accepted'",
            "DELETE FROM identity_mapping_operation",
        ):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                session.workflows._r._db.execute(sql)


def test_source_refresh_invalidates_old_identity_and_requires_explicit_rereview(tmp_path):
    state, subject, source, request, mapping = prepared(tmp_path)
    accepted = review(state, mapping)
    context = mutation(key="refresh-directory-observation")
    with state.write(context) as session:
        refreshed = WorkflowDirectoryRepository(session.workflows._r).capture_directory(
            source.case_id,
            RefreshWorkRequest(expected_revision=source.revision),
            [evidence("b", revision="test-v2")],
            context,
        )
        assert refreshed.reopened_reason == "DIRECTORY_OBSERVATION_CHANGED"
        assert repository(session).view(mapping.mapping_id, context).effective_state == "stale"
        assert session.workflows.get(source.case_id, context, 1) == source
    with pytest.raises(Conflict, match="current complete"):
        review(state, accepted, key="accept-stale-source")
    context = mutation(key="replace-identity-observations")
    with state.write(context) as session:
        replaced = repository(session).replace(
            mapping.mapping_id,
            ReplaceIdentityObservations(
                subject=pointer(subject),
                source=pointer(refreshed),
                purpose=request.purpose,
                rationale="Changed source requires a new review",
                expected_revision=accepted.revision,
                expected_sha256=accepted.sha256,
            ),
            context,
        )
        assert replaced.status == "unresolved"
        assert repository(session).get(mapping.mapping_id, context, accepted.revision) == accepted
    assert review(state, replaced, key="accept-new-source").status == "accepted"


def test_directory_refresh_rejects_changed_candidate_without_partial_revision(tmp_path):
    state, _, source, _, _ = prepared(tmp_path)
    other = evidence("c").model_copy(update={"evidence_id": source.evidence[0].evidence_id})
    context = mutation(key="invalid-directory-replacement")
    with state.write(context) as session:
        with pytest.raises(ContractViolation, match="silently replaced"):
            WorkflowDirectoryRepository(session.workflows._r).capture_directory(
                source.case_id,
                RefreshWorkRequest(expected_revision=source.revision),
                [other],
                context,
            )
        assert session.workflows.get(source.case_id, context) == source


def test_changed_directory_cannot_reuse_prior_no_match_even_after_manual_review(tmp_path):
    from test_policies import create as create_policy, publish
    from test_policy_review_regressions import make_reviewer, refresh

    state = initialized_state(tmp_path)
    subject = work(state)
    policy = publish(state, create_policy(state))
    context = mutation(key="identity-policy-application")
    with state.write(context) as session:
        applied = session.workflows.apply_policy(
            subject.case_id,
            ApplyPolicyRequest(
                expected_revision=subject.revision,
                policy_id=policy.policy_id,
                policy_revision=policy.revision,
                policy_sha256=policy.sha256,
            ),
            context,
        )
    screened = refresh(state, applied)
    context = mutation(key="refresh-after-no-match")
    with state.write(context) as session:
        changed = WorkflowDirectoryRepository(session.workflows._r).capture_directory(
            subject.case_id,
            RefreshWorkRequest(expected_revision=screened.revision),
            [evidence("a", revision="test-v2")],
            context,
        )
        assert all(item.kind != "screening" for item in changed.evidence)
        assert changed.content.checks[0].required
        assert changed.content.checks[0].execution == "not_requested"
        assert changed.content.checks[0].evidence_ids == []
        assert session.workflows.get(subject.case_id, context, screened.revision) == screened
    tampered = changed.content.model_copy(deep=True)
    tampered.checks = screened.content.checks
    context = mutation(key="reuse-previous-no-match")
    with state.write(context) as session:
        with pytest.raises(ContractViolation):
            session.workflows.update(
                subject.case_id,
                UpdateWorkRequest(expected_revision=changed.revision, content=tampered),
                context,
            )
    # Human labels/receipts alone cannot recreate missing source execution.
    content = changed.content.model_copy(deep=True)
    content.scope.relationship, content.scope.activity = "Supplier", "Test service"
    check = content.checks[0]
    check.execution, check.outcome = "succeeded", "candidate_finding"
    check.identity, check.review = "corroborated", "accepted"
    check.receipt, check.rationale = "Manual receipt", "Manual interpretation"
    check.valid_until = (NOW + timedelta(days=1)).date()
    content.decision = WorkDecision(
        disposition="approved", rationale="Attempted approval without fresh checks"
    )
    reviewer = make_reviewer(state)
    context = mutation(principal=reviewer, key="manual-approval-after-directory-change")
    with state.write(context) as session:
        with pytest.raises(ContractViolation, match="Required evidence"):
            session.workflows.update(
                subject.case_id,
                UpdateWorkRequest(expected_revision=changed.revision, content=content),
                context,
            )
