"""Platform capability decisions, meaning review blocking and tenant-scoped impact."""

import sqlite3
from datetime import UTC, datetime

import pytest
from test_app_state import initialized_state, make_state, mutation, read
from test_workflows import body, evidence

from cpdi_contracts import (
    Conflict,
    ContractViolation,
    CreateApiClientRequest,
    Forbidden,
    canonical_json_hash,
)
from cpdi_contracts.source_operations import (
    CapabilityDecisionCommand,
    CapabilityGate,
    MeaningContract,
    MeaningDecisionCommand,
    MeaningFacets,
)
from cpdi_contracts.workflows import WorkEvidence

PASSING = [
    CapabilityGate(
        gate="schema", state="passed", code="LAST_RUN_ACCEPTED", detail="Última lectura."
    ),
    CapabilityGate(gate="semantic", state="passed", code="CONTRACT_REVIEWED", detail="Revisado."),
]


@pytest.fixture
def state(tmp_path):
    return initialized_state(tmp_path)


def principal(state, role, key):
    ctx = mutation(key=key)
    with state.write(ctx) as session:
        return session.principals.create_api_client(
            CreateApiClientRequest(tenant_id="tenant-a", display_name=role, roles=[role]), ctx
        ).client.api_client_id


def decide(state, action, key, actor="admin-a", expected=None, gates=PASSING, index="a" * 64):
    ctx = mutation(key=key, principal=actor)
    with state.write(ctx) as session:
        return session.source_operations.decide(
            "organization_screening",
            CapabilityDecisionCommand(
                expected_revision=expected,
                action=action,
                reason="Deriva de esquema detectada en la última lectura de la fuente.",
                customer_message="La verificación en listas está en mantenimiento.",
            ),
            ctx,
            gates=gates,
            index_sha256=index,
        )


def serving(state):
    with state.read(read()) as session:
        return session.source_operations.serving_state("organization_screening")


def contract(sha="b" * 64):
    return MeaningContract(
        mapping_id="ofac-organization-names/1",
        kind="source_extension",
        source_identity="ofac-sanctions-list-service:SDN.CSV+ALT.CSV",
        status="executable_candidate_projection_not_identity_resolution",
        contract_sha256=sha,
        facets=MeaningFacets(
            grain="one listing",
            units=[],
            universe=[],
            crosswalk=[],
            partition=[],
            time_basis=[],
            evidence=[],
            warnings=[],
        ),
        used_by=["organization_screening"],
    )


def review(state, decision, key, actor="admin-a", expected=None, sha="b" * 64, current=None):
    ctx = mutation(key=key, principal=actor)
    with state.write(ctx) as session:
        return session.source_operations.decide_meaning(
            MeaningDecisionCommand(
                mapping_id="ofac-organization-names/1",
                contract_sha256=sha,
                expected_revision=expected,
                decision=decision,
                rationale="Revisé grano, universo y partición del contrato exacto.",
                evidence_checked=["universe", "grain"],
            ),
            ctx,
            contract=current or contract(sha),
        )


def test_transitions_are_immutable_idempotent_and_restorable_only_with_evidence(state, tmp_path):
    assert serving(state).state == "active"
    quarantined = decide(state, "quarantine", "cap-quarantine")
    assert decide(state, "quarantine", "cap-quarantine") == quarantined
    assert serving(state).state == "quarantined"
    assert serving(state).customer_message.startswith("La verificación")
    with pytest.raises(Conflict):
        decide(state, "quarantine", "cap-again", expected=1)
    with pytest.raises(Conflict):
        decide(state, "restore", "cap-stale")
    with pytest.raises(ContractViolation):
        decide(state, "restore", "cap-no-evidence", expected=1, index=None)
    failing = [PASSING[0].model_copy(update={"state": "failed", "code": "SCHEMA_CHANGED"})]
    with pytest.raises(ContractViolation):
        decide(state, "restore", "cap-failing", expected=1, gates=failing)
    withdrawn = decide(state, "withdraw", "cap-withdraw", expected=1)
    restored = decide(state, "restore", "cap-restore", expected=2)
    assert restored.previous_sha256 == withdrawn.sha256
    assert restored.decided_by_tenant == "tenant-a"
    reopened = make_state(tmp_path)
    reopened.initialize()
    with reopened.read(read()) as session:
        assert session.source_operations.serving_state("organization_screening").state == "active"
        page = session.source_operations.decisions("organization_screening", read())
    assert [item.action for item in page.items] == ["restore", "withdraw", "quarantine"]
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM source_capability_decision")


def test_only_source_stewards_decide_and_decisions_are_platform_wide(state):
    admin = principal(state, "workspace_admin", "workspace-admin")
    steward = principal(state, "data_steward", "steward-identity")
    with pytest.raises(Forbidden):
        decide(state, "quarantine", "cap-admin", actor=admin)
    with pytest.raises(Forbidden):
        review(state, "reject", "meaning-admin", actor=admin)
    decide(state, "quarantine", "cap-steward", actor=steward)
    tenant_b = read("tenant-b", "admin-b")
    with state.read(tenant_b) as session:
        # The serving path is shared; another tenant sees the operational state only.
        assert session.source_operations.serving_state("organization_screening").state == (
            "quarantined"
        )
        assert session.source_operations.impact(tenant_b, "organization_screening") == (
            {"case": 0, "report": 0, "watch": 0},
            [],
            False,
        )
    steward_read = read(principal=steward)
    with state.read(steward_read) as session:
        # Stewards lack case:read and never see private dossiers through impact.
        assert session.source_operations.impact(steward_read, "organization_screening") is None


def test_meaning_rejection_blocks_used_capability_until_current_content_is_approved(state):
    rejected = review(state, "reject", "meaning-reject")
    assert rejected.affected_capabilities == ["organization_screening"]
    blocked = serving(state)
    assert blocked.state == "blocked_by_meaning_review"
    assert blocked.blocking_contracts == ["ofac-organization-names/1"]
    with pytest.raises(Conflict):
        review(state, "approve", "meaning-stale-content", expected=1, current=contract("c" * 64))
    with pytest.raises(ContractViolation):
        review(state, "reject", "meaning-same", expected=1)
    decide(state, "quarantine", "cap-during-reject")
    with pytest.raises(ContractViolation):
        decide(state, "restore", "cap-restore-rejected", expected=1)
    approved = review(state, "approve", "meaning-approve", expected=1, sha="c" * 64)
    assert approved.previous_sha256 == rejected.sha256
    assert serving(state).state == "quarantined"
    decide(state, "restore", "cap-restore-approved", expected=1)
    assert serving(state).state == "active"
    with state.read(read()) as session:
        history = session.source_operations.meaning_history("ofac-organization-names/1", read())
        assert [item.decision for item in history.items] == ["approve", "reject"]
        digest = canonical_json_hash(
            {
                "action": "meaning",
                "body": MeaningDecisionCommand(
                    mapping_id="ofac-organization-names/1",
                    contract_sha256="c" * 64,
                    expected_revision=1,
                    decision="approve",
                    rationale="Revisé grano, universo y partición del contrato exacto.",
                    evidence_checked=["universe", "grain"],
                ).model_dump(mode="json"),
            }
        )
        assert session.source_operations.operation("meaning-approve", digest, read()) == approved


def test_impact_lists_only_the_tenants_visible_dependent_work(state):
    request = body()
    screening = WorkEvidence(
        evidence_id="we-screening",
        kind="screening",
        source_identity="company-candidate-test:OFAC_SDN",
        source_revision="sha256:test",
        observed_at=datetime(2026, 8, 27, tzinfo=UTC),
        complete=True,
        payload={"isolated_test": "not a production observation"},
        sha256=canonical_json_hash({"isolated_test": "not a production observation"}),
    )
    ctx = mutation(key="impact-case")
    with state.write(ctx) as session:
        affected = session.workflows.create(request, [evidence(), screening], ctx)
    ctx = mutation(key="impact-unaffected-case")
    with state.write(ctx) as session:
        unaffected = session.workflows.create(body(), [evidence()], ctx)
    with state.read(read()) as session:
        page = session.source_operations.affected_work(read(), "organization_screening", "case")
        assert page.items == []  # nothing is affected while the capability serves
    decide(state, "quarantine", "impact-quarantine")
    with state.read(read()) as session:
        page = session.source_operations.affected_work(read(), "organization_screening", "case")
        counts, sample, capped = session.source_operations.impact(read(), "organization_screening")
    assert [item.case_id for item in page.items] == [affected.case_id]
    assert page.items[0].serving_state == "quarantined"
    assert counts == {"case": 1, "report": 0, "watch": 0} and not capped
    assert unaffected.case_id not in {item.case_id for item in sample}
    tenant_b = read("tenant-b", "admin-b")
    with state.read(tenant_b) as session:
        assert (
            session.source_operations.affected_work(
                tenant_b, "organization_screening", "case"
            ).items
            == []
        )
