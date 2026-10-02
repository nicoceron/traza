"""Per-layer authority and exact retained brief impact in isolated P05 state."""

from pathlib import Path

import pytest
from test_app_state import initialized_state, mutation, read
from test_workflows import body, evidence

from cpdi_app_state.geo_source_impact import geo_evidence_capabilities
from cpdi_contracts import ContractViolation, DependencyUnavailable, NotFound, canonical_json_hash
from cpdi_contracts.geo_briefs import CityBriefPreview
from cpdi_contracts.source_operations import CapabilityDecisionCommand, CapabilityGate
from cpdi_contracts.workflows import IssueWorkReport, UpdateWorkRequest, WorkDecision, WorkEvidence

PRIMARY = "geo:bogota-census-2018"
HAZARD = "geo:bogota-hazard-flood"
ROOT = Path(__file__).resolve().parents[3]


def decision(state, capability, action, *, expected=None, gates=(), key=None):
    context = mutation(key=key or f"{capability}:{action}")
    with state.write(context) as session:
        return session.source_operations.decide(
            capability,
            CapabilityDecisionCommand(
                action=action,
                expected_revision=expected,
                reason="Isolated manual geographic source review.",
                customer_message="Esta capa está en revisión por el operador.",
            ),
            context,
            gates=gates,
            index_sha256="a" * 64,
        )


def create(state):
    fixture = CityBriefPreview.model_validate_json(
        (ROOT / "fixtures/geography/city-brief.json").read_text()
    )
    brief = CityBriefPreview.build(fixture.request, fixture.snapshots, "tenant-a", "admin-a")
    payload = brief.model_dump(mode="json")
    item = WorkEvidence(
        evidence_id="geo-isolated",
        kind="market",
        source_identity="city-brief/1",
        source_revision=brief.sha256,
        observed_at=evidence().observed_at,
        complete=True,
        payload=payload,
        sha256=canonical_json_hash(payload),
    )
    unassessed = evidence().model_copy(update={"evidence_id": "other-market", "kind": "market"})
    context = mutation(key="create-geo-control")
    with state.write(context) as session:
        return session.workflows.create(
            body().model_copy(update={"kind": "market"}), [item, unassessed], context
        )


def test_geo_restore_requires_positive_retained_proof_and_same_transaction_gate(tmp_path):
    state = initialized_state(tmp_path)
    first = decision(state, PRIMARY, "quarantine")
    for gates in (
        [],
        [
            CapabilityGate(
                gate="schema", state="not_evaluated", code="NOT_CONFIGURED", detail="No proof."
            )
        ],
        [
            CapabilityGate(
                gate="schema", state="passed", code="LAST_RUN_ACCEPTED", detail="Wrong proof."
            )
        ],
    ):
        with pytest.raises(ContractViolation, match="Restore requires"):
            decision(state, PRIMARY, "restore", expected=1, gates=gates)
    with state.read(read()) as session:
        with pytest.raises(DependencyUnavailable) as failure:
            session.source_operations.require_active(PRIMARY)
        assert failure.value.to_error_detail().code == "CAPABILITY_QUARANTINED"
        session.source_operations.require_active("geo:bogota-buildings")
        session.source_operations.require_active("organization_screening")
    gates = [
        CapabilityGate(
            gate="schema",
            state="passed",
            code="GEO_RETAINED_REVISION_VERIFIED",
            detail="Exact retained proof.",
        )
    ]
    restored = decision(state, PRIMARY, "restore", expected=1, gates=gates)
    assert restored.revision == first.revision + 1
    assert decision(state, PRIMARY, "restore", expected=1, gates=gates) == restored
    with state.write(mutation(key="guard-current-geo")) as session:
        session.source_operations.require_active(PRIMARY)


def test_exact_primary_and_hazard_impact_do_not_flag_unrelated_market_or_rewrite_report(tmp_path):
    state = initialized_state(tmp_path)
    first = create(state)
    context = mutation(key="review-geo-control")
    content = first.content.model_copy(deep=True)
    content.decision = WorkDecision(
        disposition="needs_information", rationale="Isolated source review"
    )
    with state.write(context) as session:
        work = session.workflows.update(
            first.case_id, UpdateWorkRequest(expected_revision=1, content=content), context
        )
    context = mutation(key="report-geo-control")
    with state.write(context) as session:
        report = session.workflows.request_report(
            work.case_id, IssueWorkReport(expected_revision=2), context
        )
    decision(state, HAZARD, "withdraw")
    decision(state, "geo:bogota-buildings", "quarantine")
    with state.read(read()) as session:
        checked = session.source_operations.workflow_impact(work.case_id, read(), revision=1)
        assert checked.work_sha256 == first.sha256
        assert {item.capability_id: item.serving_state for item in checked.capabilities} == {
            PRIMARY: "active",
            HAZARD: "withdrawn",
        }
        assert all(item.evidence_ids == ["geo-isolated"] for item in checked.capabilities)
        assert checked.unassessed_evidence_ids == ["other-market"]
        affected = session.source_operations.affected_work(read(), HAZARD, "report")
        assert [(item.item_id, item.case_revision) for item in affected.items] == [
            (report.report_id, 2)
        ]
        assert (
            session.source_operations.affected_work(read(), "geo:bogota-buildings", "case").items
            == []
        )
        assert session.workflows.get(work.case_id, read(), 1) == first
        assert session.workflows.get(work.case_id, read(), 2) == work
    with state.read(read("tenant-b", "admin-b")) as session:
        with pytest.raises(NotFound):
            session.source_operations.workflow_impact(
                work.case_id, read("tenant-b", "admin-b"), revision=1
            )


def test_invalid_inner_geo_binding_and_other_tenant_stay_unassessed(tmp_path):
    state = initialized_state(tmp_path)
    work = create(state)
    item = next(item for item in work.evidence if item.evidence_id == "geo-isolated")
    assert geo_evidence_capabilities(item, "tenant-b") == frozenset()
    changed = item.model_copy(deep=True)
    changed.payload["snapshots"][0]["selector"]["related_revisions"] = {}
    # Even a recomputed outer evidence hash cannot repair its internal snapshot
    # binding, so it cannot gain a clean or unrelated operational annotation.
    changed = changed.model_copy(update={"sha256": canonical_json_hash(changed.payload)})
    assert geo_evidence_capabilities(changed, "tenant-a") == frozenset()
