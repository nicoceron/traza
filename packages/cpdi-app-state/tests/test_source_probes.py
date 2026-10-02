"""Real SQLite command admission/replay and immutable metadata-probe recovery."""

import sqlite3
from datetime import timedelta

import pytest
from test_app_state import initialized_state, mutation, read
from test_source_schema_incidents import monitor

from cpdi_contracts import Conflict, ContractViolation, Forbidden, IntegrityFailure
from cpdi_contracts.source_incidents import (
    DirectorySchemaBinding,
    DirectorySchemaFailure,
    DirectorySchemaProof,
    SchemaRestoreProof,
    incident_snapshot,
)
from cpdi_contracts.source_operations import CapabilityDecisionCommand, CapabilityGate


@pytest.fixture
def state(tmp_path):
    value = initialized_state(tmp_path)
    value.register_internal_service("source-monitor")
    return value


def admit(state, key="directory-probe-test", context=None, **kwargs):
    context = context or mutation(key=key)
    with state.write(context) as session:
        return session.source_probes.admit(
            DirectorySchemaBinding(expected_schema_sha256="a" * 64), context, **kwargs
        )


def finish(state, admission, **kwargs):
    context = monitor()
    with state.write(context) as session:
        return session.source_probes.complete(admission, context, **kwargs)


def proof(state):
    return DirectorySchemaProof(
        expected_schema_sha256="a" * 64,
        response_sha256="b" * 64,
        observed_at=state._clock.now_utc(),
    )


def test_admission_and_terminal_replay_are_actor_intent_bound_and_do_not_re_admit(state):
    value, accepted = admit(state)
    assert accepted and value.result is None
    assert admit(state) == (value, False)
    completed = finish(state, value.admission, proof=proof(state))
    assert completed.result.state == "verified"
    assert admit(state) == (completed, False)
    with pytest.raises(Conflict, match="intent changed"):
        admit(state, incident_snapshot_sha256="e" * 64)
    # Another current platform operator cannot borrow the first actor's receipt.
    with state._database.connection() as db:
        db.execute(
            "INSERT INTO identity_principal SELECT 'other-admin',principal_type,tenant_id,"
            "roles_json,permissions_json,active,created_at FROM identity_principal "
            "WHERE principal_id='admin-a'"
        )
    with pytest.raises(Conflict, match="another actor"):
        admit(state, context=mutation(principal="other-admin", key="directory-probe-test"))
    assert finish(state, value.admission, error_code="SOURCE_PROBE_FETCH_FAILED") == completed
    with state._database.connection() as db:
        for table in ("source_schema_probe_admission", "source_schema_probe_result"):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                db.execute(f"DELETE FROM {table}")  # noqa: S608
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                db.execute(f"UPDATE {table} SET sha256=sha256")  # noqa: S608


def test_active_admission_cooldown_and_expired_reconciliation_are_bounded(state):
    value, _ = admit(state)
    with pytest.raises(Conflict, match="running"):
        admit(state, key="second-probe")
    finish(state, value.admission, proof=proof(state))
    with pytest.raises(ContractViolation) as failure:
        admit(state, key="second-probe")
    assert failure.value.to_error_detail().code == "SOURCE_PROBE_COOLDOWN"
    state._clock.value += timedelta(seconds=61)
    next_value, accepted = admit(state, key="second-probe")
    assert accepted
    state._clock.value += timedelta(seconds=61)
    context = mutation(key="recover-only")
    with state.write(context) as session:
        interrupted = session.source_probes.reconcile("second-probe", context)
    assert interrupted.result.state == "interrupted"
    assert admit(state, key="second-probe") == (interrupted, False)
    assert finish(state, next_value.admission, proof=proof(state)) == interrupted


def test_drift_and_terminal_receipt_commit_atomically_and_requester_cannot_finish(state):
    value, _ = admit(state)
    failure = DirectorySchemaFailure(
        expected_schema_sha256="a" * 64,
        observed_schema_sha256="b" * 64,
        response_sha256="c" * 64,
        observation_id="directory-probe-" + value.admission.sha256,
        observed_at=state._clock.now_utc(),
    )
    context = mutation()
    with state.write(context) as session, pytest.raises(Forbidden):
        session.source_probes.complete(value.admission, context, failure=failure)
    with state._database.connection() as db:
        db.execute(
            "CREATE TRIGGER isolated_fail_probe BEFORE INSERT ON source_schema_probe_result "
            "BEGIN SELECT RAISE(ABORT,'isolated-probe-failure'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="isolated-probe-failure"):
        finish(state, value.admission, failure=failure)
    with state.read(read()) as session:
        assert session.source_incidents.active("company_directory") == []
    with state._database.connection() as db:
        db.execute("DROP TRIGGER isolated_fail_probe")
    done = finish(state, value.admission, failure=failure)
    assert done.result.state == "drift"
    with state.read(read()) as session:
        assert (
            session.source_incidents.active("company_directory")[0].incident == done.result.incident
        )


def test_failed_and_expired_proofs_cannot_become_healthy_or_relax_source_binding(state):
    value, _ = admit(state)
    with pytest.raises(IntegrityFailure):
        finish(
            state,
            value.admission,
            proof=proof(state).model_copy(update={"expected_schema_sha256": "f" * 64}),
        )
    state._clock.value += timedelta(seconds=61)
    assert finish(state, value.admission, proof=proof(state)).result.state == "interrupted"


def test_readback_rechecks_current_principal_after_completion(state):
    value, _ = admit(state)
    finish(state, value.admission, proof=proof(state))
    with state._database.connection() as db:
        db.execute("UPDATE identity_principal SET active=0 WHERE principal_id='admin-a'")
    with state.read(read()) as session, pytest.raises(ContractViolation):
        session.source_probes.read("directory-probe-test", read())


def test_reconcile_before_late_drift_keeps_terminal_receipt_and_restored_replay_stays_resolved(
    state,
):
    value, _ = admit(state)
    state._clock.value += timedelta(seconds=61)
    context = mutation(key="reconcile-before-worker")
    with state.write(context) as session:
        interrupted = session.source_probes.reconcile("directory-probe-test", context)
    failure = DirectorySchemaFailure(
        expected_schema_sha256="a" * 64,
        observed_schema_sha256="b" * 64,
        response_sha256="c" * 64,
        observation_id="directory-probe-" + value.admission.sha256,
        observed_at=state._clock.now_utc(),
    )
    assert finish(state, value.admission, failure=failure) == interrupted
    with state.read(read()) as session:
        incidents = session.source_incidents.active("company_directory")
        assert len(incidents) == 1
        assert session.source_operations.serving_state("company_directory").state == "quarantined"
    stamp = state._clock.now_utc()
    evidence = SchemaRestoreProof(
        incident_ids=[item.incident.incident_id for item in incidents],
        snapshot_sha256=incident_snapshot(incidents),
        started_at=stamp,
        completed_at=stamp,
        sources=[proof(state).model_copy(update={"observed_at": stamp})],
    )
    context = mutation(key="human-restore-late-incident")
    with state.write(context) as session:
        session.source_operations.decide(
            "company_directory",
            CapabilityDecisionCommand(
                expected_revision=None,
                action="restore",
                incident_snapshot_sha256=evidence.snapshot_sha256,
                reason="Reviewed the exact late source observation and metadata proof.",
                customer_message="Directorio disponible después de verificar el esquema.",
            ),
            context,
            gates=[
                CapabilityGate(
                    gate="schema", state="passed", code="ISOLATED_VALID", detail="Fixture proof"
                )
            ],
            index_sha256="f" * 64,
            schema_proof=evidence,
        )
    # The same already-recorded observation may be replayed after restore; it
    # must not create a new recurrence or replace the immutable interruption.
    assert finish(state, value.admission, failure=failure) == interrupted
    with state.read(read()) as session:
        assert session.source_incidents.active("company_directory") == []
        assert session.source_operations.serving_state("company_directory").state == "active"
