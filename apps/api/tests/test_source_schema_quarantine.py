"""Full HTTP quarantine/privileged-restore flow over isolated source metadata."""

import asyncio

import pytest
from ops.runtime.opportunity_reads import OpportunityReads
from ops.runtime.source_drift import BuyerSchemaMonitor
from ops.runtime.source_operations import SourceOperationsIndex
from ops.tests.test_source_drift import FakeHttp
from test_operations_routes import application, client_for, relationship_case

from cpdi_api.capability_gate import CapabilityGate, GatedOpportunityReads
from cpdi_contracts import ContractViolation, ReadContext
from cpdi_contracts.opportunities import BuyerScope

BASE = "/v1/source-operations/capabilities/buyer_discovery"
DISCOVER = "/v1/buyer-discovery?stage=plans&term=isolated&year=2025&limit=2"


@pytest.fixture
def flow(api_bundle, tmp_path, monkeypatch):
    from ops.runtime import opportunity_reads, source_drift

    FakeHttp.calls, FakeHttp.requests, FakeHttp.mode = 0, [], "schema"
    monkeypatch.setattr(opportunity_reads, "ManagedHttpClient", FakeHttp)
    monkeypatch.setattr(source_drift, "ManagedHttpClient", FakeHttp)
    api_bundle.state.register_internal_service("source-monitor")
    reader = OpportunityReads(
        tmp_path / "buyer",
        scratch_root=tmp_path / "scratch",
        now=lambda: api_bundle.state._clock.now_utc().timestamp(),
        schema_monitor=BuyerSchemaMonitor(api_bundle.state),
    )
    index = SourceOperationsIndex(opportunity_reads=reader, now=reader.now)
    client = application(api_bundle, opportunity_reads=reader, source_operations=index)
    steward = client_for(api_bundle, "data_steward", "schema-steward")
    return client, steward, reader, index


def command(detail):
    return {
        "action": "restore",
        "expected_revision": None,
        "incident_snapshot_sha256": detail["schema_incident_snapshot_sha256"],
        "reason": "Reviewed the exact source schema proof and incident scope.",
        "customer_message": "La consulta está disponible después de verificar el esquema.",
    }


def test_real_read_quarantine_exact_operator_proof_restore_and_replay(api_bundle, flow):
    client, steward, _reader, _index = flow
    prior_case = relationship_case(api_bundle)
    response = client.get(DISCOVER, headers=api_bundle.auth)
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "BUYER_SCHEMA_CHANGED"
    calls = FakeHttp.calls
    assert (
        client.get(DISCOVER, headers=api_bundle.auth).json()["error"]["code"]
        == "CAPABILITY_QUARANTINED"
    )
    assert FakeHttp.calls == calls
    assert client.get(BASE, headers=api_bundle.auth).status_code == 403
    detail = client.get(BASE, headers=steward).json()
    assert detail["serving"]["state"] == "quarantined"
    assert len(detail["schema_incidents"]) == 1
    restore = command(detail)
    assert (
        client.post(
            BASE + "/decisions",
            json=restore,
            headers={**api_bundle.auth, "Idempotency-Key": "schema-denied"},
        ).status_code
        == 403
    )
    calls = FakeHttp.calls
    missing = client.post(
        BASE + "/decisions",
        json={**restore, "incident_snapshot_sha256": None},
        headers={**steward, "Idempotency-Key": "schema-missing-snapshot"},
    )
    assert missing.status_code == 409, missing.text
    assert FakeHttp.calls == calls
    FakeHttp.mode = "valid"
    saved = client.post(
        BASE + "/decisions", json=restore, headers={**steward, "Idempotency-Key": "schema-restore"}
    )
    assert saved.status_code == 200, saved.text
    detail = client.get(BASE, headers=steward).json()
    assert detail["serving"]["state"] == "active" and detail["schema_incidents"] == []
    # Replay succeeds without another network probe, even if the source is now down.
    FakeHttp.mode = "timeout"
    calls = FakeHttp.calls
    replay = client.post(
        BASE + "/decisions", json=restore, headers={**steward, "Idempotency-Key": "schema-restore"}
    )
    assert replay.status_code == 200 and replay.json() == saved.json()
    assert FakeHttp.calls == calls
    with api_bundle.state.read(
        ReadContext(trace_id="schema-retained-check", principal_id="admin-a", tenant_id="tenant-a")
    ) as session:
        assert (
            session.workflows.get(
                prior_case.case_id, session.source_operations._r._guard.context
            ).sha256
            == prior_case.sha256
        )


def test_unavailable_probe_never_reopens_capability(api_bundle, flow):
    client, steward, _reader, _index = flow
    assert client.get(DISCOVER, headers=api_bundle.auth).status_code == 400
    detail = client.get(BASE, headers=steward).json()
    FakeHttp.mode = "503"
    failed = client.post(
        BASE + "/decisions",
        json=command(detail),
        headers={**steward, "Idempotency-Key": "schema-probe-fails"},
    )
    assert failed.status_code == 503, failed.text
    assert failed.json()["error"]["code"] == "CAPABILITY_SCHEMA_PROBE_FAILED"
    assert client.get(BASE, headers=steward).json()["serving"]["state"] == "quarantined"


def test_another_observation_during_probe_prevents_restore_commit(api_bundle, flow, monkeypatch):
    client, steward, reader, index = flow
    assert client.get(DISCOVER, headers=api_bundle.auth).status_code == 400
    detail = client.get(BASE, headers=steward).json()
    actual = index.revalidate_schema

    async def concurrent(capability, incidents):
        result = await actual(capability, incidents)
        # Another in-flight source failure with the same fingerprint still matters.
        value = incidents[0].latest_observation.model_copy(
            update={
                "observation_id": "buyer-concurrent:metadata_after",
                "observed_at": api_bundle.state._clock.now_utc(),
            }
        )
        reader.schema_monitor.record(value)
        return result

    monkeypatch.setattr(index, "revalidate_schema", concurrent)
    FakeHttp.mode = "valid"
    failed = client.post(
        BASE + "/decisions",
        json=command(detail),
        headers={**steward, "Idempotency-Key": "schema-concurrent"},
    )
    assert failed.status_code == 409, failed.text
    after = client.get(BASE, headers=steward).json()
    assert after["serving"]["state"] == "quarantined" and after["decisions"] == []


def test_inflight_success_is_rejected_when_another_request_detects_drift(api_bundle, flow):
    _client, _steward, reader, _index = flow
    state = api_bundle.state

    def scope(term="isolated"):
        return BuyerScope(stage="plans", term=term, year=2025, limit=2)

    FakeHttp.mode = "valid"

    class ConcurrentReader:
        async def read(self, request):
            result = await reader.read(request)
            FakeHttp.mode = "schema"
            with pytest.raises(ContractViolation):
                await reader.read(scope("another isolated request"))
            return result

    with pytest.raises(ContractViolation) as failure:
        asyncio.run(GatedOpportunityReads(ConcurrentReader(), CapabilityGate(state)).read(scope()))
    assert failure.value.to_error_detail().code == "CAPABILITY_QUARANTINED"
    assert reader.cache.lookup(reader.cache_key(scope())) is not None
