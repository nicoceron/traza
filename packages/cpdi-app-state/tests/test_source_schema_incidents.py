"""Isolated producer incidents; no source network or customer writes."""

import json
from datetime import timedelta

import pytest
from test_app_state import NOW, initialized_state, make_state, mutation, read

from cpdi_app_state.source_incidents import SourceIncidentRepository
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    Forbidden,
    IntegrityFailure,
    MutationContext,
    canonical_json_hash,
)
from cpdi_contracts.source_incidents import (
    BuyerSchemaFailure,
    BuyerSchemaProof,
    SchemaRestoreProof,
    incident_snapshot,
)
from cpdi_contracts.source_operations import CapabilityDecisionCommand, CapabilityGate


@pytest.fixture
def state(tmp_path):
    value = initialized_state(tmp_path)
    value.register_internal_service("source-monitor")
    return value


def observation(key="buyer-isolated:metadata_before", **changes):
    return BuyerSchemaFailure.model_validate(
        dict(
            source_id="9sue-ezhx",
            producer_version="buyer-discovery/1",
            expected_schema_sha256="a" * 64,
            observation_id=key,
            observed_schema_sha256="b" * 64,
            response_sha256="c" * 64,
            observed_at=NOW,
            **changes,
        )
    )


def monitor(key="source-incident-test"):
    return MutationContext(
        trace_id=key,
        principal_id="source-monitor",
        purpose_code="source_schema_monitor",
        idempotency_key=key,
    )


def record(state, value, context=None):
    context = context or monitor()
    with state.write(context) as session:
        return SourceIncidentRepository(session.source_operations._r).record(value, context)


def active(state):
    with state.read(read()) as session:
        return SourceIncidentRepository(session.source_operations._r).active("buyer_discovery")


def proof(state):
    items = active(state)
    failures = {
        item.incident.first_observation.source_id: item.incident.first_observation for item in items
    }
    start = state._clock.now_utc()
    return SchemaRestoreProof(
        incident_ids=[item.incident.incident_id for item in items],
        snapshot_sha256=incident_snapshot(items),
        started_at=start,
        completed_at=start,
        sources=[
            BuyerSchemaProof(
                source_id=source,
                producer_version=item.producer_version,
                expected_schema_sha256=item.expected_schema_sha256,
                response_sha256="d" * 64,
                observed_at=start,
            )
            for source, item in failures.items()
        ],
    )


def verify(state, value):
    with state.read(read()) as session:
        return SourceIncidentRepository(session.source_operations._r).validate_restore(
            "buyer_discovery", value
        )


def test_duplicate_observations_share_one_incident_but_replay_is_exact(state):
    first = record(state, observation())
    assert record(state, observation()) == first
    second = observation("buyer-second:metadata_before")
    assert record(state, second) == first
    assert active(state)[0].latest_observation == second
    with pytest.raises(Conflict, match="replay changed"):
        record(state, observation().model_copy(update={"response_sha256": "d" * 64}))
    state._clock.value += timedelta(days=1)
    assert record(state, observation()) == first  # Replay never expires into a new incident.


def test_unprivileged_or_other_internal_service_cannot_record(state):
    for context in [
        mutation(),
        monitor().model_copy(update={"principal_id": "report-callback"}),
        monitor().model_copy(update={"tenant_id": "tenant-a"}),
    ]:
        with pytest.raises(Forbidden):
            record(state, observation(), context)
    assert active(state) == []


def test_foreign_capability_source_and_transport_cannot_form_incident():
    for changes in [
        {"capability_id": "organization_screening"},
        {"source_id": "publisher-unknown"},
        {"code": "HTTP_503"},
        {"category": "transport"},
    ]:
        with pytest.raises(ValueError):
            observation().model_copy(update=changes).__class__.model_validate(
                observation().model_dump(mode="json") | changes
            )


def test_restore_proof_pins_exact_sources_and_current_observations(state):
    record(state, observation())
    current = proof(state)
    assert len(verify(state, current)) == 1
    with pytest.raises(ContractViolation, match="fresh schema"):
        verify(state, None)
    altered = current.sources[0].model_copy(update={"expected_schema_sha256": "e" * 64})
    with pytest.raises(ContractViolation, match="different bindings"):
        verify(state, current.model_copy(update={"sources": [altered]}))
    # An identical failure observed while probing changes the snapshot too.
    record(state, observation("buyer-concurrent:metadata_after"))
    with pytest.raises(Conflict, match="changed during"):
        verify(state, current)


def test_new_incident_and_expired_probe_cannot_be_restored(state):
    record(state, observation())
    prior = proof(state)
    record(
        state,
        observation("buyer-different:metadata_before").model_copy(
            update={"observed_schema_sha256": "f" * 64}
        ),
    )
    with pytest.raises(Conflict):
        verify(state, prior)
    current = proof(state)
    state._clock.value += timedelta(minutes=6)
    with pytest.raises(ContractViolation, match="stale"):
        verify(state, current)


def restore(state, value, key="source-restore-test", expected=None):
    context = mutation(key=key)
    with state.write(context) as session:
        return session.source_operations.decide(
            "buyer_discovery",
            CapabilityDecisionCommand(
                expected_revision=expected,
                action="restore",
                incident_snapshot_sha256=value.snapshot_sha256,
                reason="Reviewed the exact metadata schema revalidation receipt.",
                customer_message="La consulta está disponible después de la revisión.",
            ),
            context,
            gates=[
                CapabilityGate(
                    gate="schema",
                    state="passed",
                    code="INCIDENT_SCHEMAS_REVALIDATED",
                    detail="Exact current schema verified.",
                )
            ],
            index_sha256="f" * 64,
            schema_proof=value,
        )


def test_restore_is_privileged_atomic_replayable_and_recurrence_is_new(state):
    first = record(state, observation())
    with state.read(read()) as session:
        assert session.source_operations.serving_state("buyer_discovery").state == "quarantined"
        assert session.source_operations.serving_state("organization_screening").state == "active"
    value = proof(state)
    decision = restore(state, value)
    assert active(state) == []
    assert restore(state, value) == decision
    assert record(state, observation()) == first  # Old producer replay never reopens.
    assert active(state) == []
    recurrence = record(state, observation("buyer-recurrence:metadata_before"))
    assert recurrence.incident_id != first.incident_id
    with state.read(read()) as session:
        assert session.source_operations.serving_state("buyer_discovery").state == "quarantined"


@pytest.mark.parametrize(
    "fault",
    [
        "payload",
        "hash",
        "incident",
        "capability",
        "decision",
        "proof",
        "proof_source",
        "proof_snapshot",
    ],
)
def test_corrupt_or_misbound_resolution_never_unblocks_serving(state, fault):
    record(state, observation())
    restore(state, proof(state))
    with state._database.connection() as db:
        db.execute("DROP TRIGGER source_schema_resolution_no_update")
        db.execute("PRAGMA foreign_keys=OFF")
        row = db.execute("SELECT * FROM source_schema_resolution").fetchone()
        raw = json.loads(row["payload_json"])
        if fault == "payload":
            raw = {"unexpected": "must fail closed"}
        elif fault == "incident":
            raw["incident_id"] = "wrong-incident"
        elif fault == "proof":
            del raw["proof"]
        elif fault == "proof_source":
            raw["proof"]["sources"][0]["source_id"] = "p6dx-8zbt"
        elif fault == "proof_snapshot":
            raw["proof"]["snapshot_sha256"] = "0" * 64
        digest = "0" * 64 if fault == "hash" else canonical_json_hash(raw)
        db.execute(
            "UPDATE source_schema_resolution SET payload_json=?,sha256=?,capability_id=?,"
            "decision_revision=?",
            (
                json.dumps(raw),
                digest,
                "organization_screening" if fault == "capability" else "buyer_discovery",
                999 if fault == "decision" else 1,
            ),
        )
        db.commit()
    with state.read(read()) as session, pytest.raises(IntegrityFailure) as failure:
        session.source_operations.serving_state("buyer_discovery")
    assert failure.value.to_error_detail().code == "SOURCE_RESOLUTION_INVALID"


def test_restart_retains_quarantine_and_verified_resolution(state, tmp_path):
    record(state, observation())
    before = active(state)
    reopened = make_state(tmp_path)
    reopened.initialize()
    assert active(reopened) == before
    with reopened.read(read()) as session:
        assert session.source_operations.serving_state("buyer_discovery").state == "quarantined"
    restore(state, proof(state))
    after = make_state(tmp_path)
    after.initialize()
    assert active(after) == []
    with after.read(read()) as session:
        assert session.source_operations.serving_state("buyer_discovery").state == "active"
