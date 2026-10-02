"""Normal operator HTTP routes with actual P05 and bounded fixture metadata I/O."""

from datetime import timedelta

import pytest
from ops.runtime.directory_schema_probe import DirectorySchemaProbes
from ops.runtime.source_drift import BuyerSchemaMonitor
from ops.tests.test_directory_schema_probe import DirectoryMetadataHttp
from test_operations_routes import Index, application, client_for

from cpdi_api.capability_gate import CapabilityGate, GatedCompanyDirectory
from cpdi_contracts import ContractViolation

BASE = "/v1/source-operations/company-directory/schema-probes"
DETAIL = "/v1/source-operations/capabilities/company_directory"


@pytest.fixture
def flow(api_bundle, monkeypatch):
    from ops.runtime import directory_schema_probe

    DirectoryMetadataHttp.requests, DirectoryMetadataHttp.mode, DirectoryMetadataHttp.callback = (
        [],
        "schema",
        None,
    )
    monkeypatch.setattr(directory_schema_probe, "ManagedHttpClient", DirectoryMetadataHttp)
    api_bundle.state.register_internal_service("source-monitor")
    probes = DirectorySchemaProbes(api_bundle.state, api_bundle.state._clock)

    class ProbeIndex(Index):
        async def probe_directory_schema(self, context):
            return await probes.execute(context)

        async def revalidate_schema(self, capability, incidents, context=None):
            assert capability == "company_directory"
            return await probes.revalidate(context, incidents)

    client = application(api_bundle, source_operations=ProbeIndex())
    return client, client_for(api_bundle, "data_steward", "directory-steward"), probes


def command(detail):
    return dict(
        action="restore",
        expected_revision=detail["decisions"][0]["revision"] if detail["decisions"] else None,
        incident_snapshot_sha256=detail["schema_incident_snapshot_sha256"],
        reason="Reviewed exact directory metadata and current incident scope.",
        customer_message="El directorio está disponible después de verificar su esquema.",
    )


def test_operator_probe_receipt_replay_and_privileged_exact_restore(api_bundle, flow):
    client, steward, _ = flow
    denied = client.post(
        BASE, json={}, headers={**api_bundle.auth, "Idempotency-Key": "directory-denied"}
    )
    assert denied.status_code == 403 and DirectoryMetadataHttp.requests == []
    rejected = client.post(
        BASE,
        json={"source_id": "arbitrary"},
        headers={**steward, "Idempotency-Key": "directory-invalid"},
    )
    assert rejected.status_code == 422 and DirectoryMetadataHttp.requests == []
    headers = {**steward, "Idempotency-Key": "directory-probe"}
    saved = client.post(BASE, json={}, headers=headers)
    assert saved.status_code == 200, saved.text
    assert saved.json()["result"]["state"] == "drift"
    assert client.get(BASE + "/directory-probe", headers=steward).json() == saved.json()
    assert client.post(BASE, json={}, headers=headers).json() == saved.json()
    assert len(DirectoryMetadataHttp.requests) == 1
    another = client_for(api_bundle, "data_steward", "directory-other-steward")
    assert client.get(BASE + "/directory-probe", headers=another).status_code == 409
    detail = client.get(DETAIL, headers=steward).json()
    assert detail["serving"]["state"] == "quarantined"
    absent = client.post(
        DETAIL + "/decisions",
        json={**command(detail), "incident_snapshot_sha256": None},
        headers={**steward, "Idempotency-Key": "directory-stale"},
    )
    assert absent.status_code == 409 and len(DirectoryMetadataHttp.requests) == 1
    DirectoryMetadataHttp.mode = "valid"
    api_bundle.state._clock.value += timedelta(seconds=61)
    restored = client.post(
        DETAIL + "/decisions",
        json=command(detail),
        headers={**steward, "Idempotency-Key": "directory-restore"},
    )
    assert restored.status_code == 200, restored.text
    assert client.get(DETAIL, headers=steward).json()["serving"]["state"] == "active"
    replay = client.post(
        DETAIL + "/decisions",
        json=command(detail),
        headers={**steward, "Idempotency-Key": "directory-restore"},
    )
    assert replay.json() == restored.json() and len(DirectoryMetadataHttp.requests) == 2


def test_restore_concurrent_observation_prevents_commit_and_inflight_directory_read_is_closed(
    api_bundle, flow, monkeypatch
):
    client, steward, probes = flow
    assert (
        client.post(
            BASE, json={}, headers={**steward, "Idempotency-Key": "directory-first"}
        ).status_code
        == 200
    )
    detail = client.get(DETAIL, headers=steward).json()
    initial = probes.revalidate

    async def concurrent(context, incidents):
        proof = await initial(context, incidents)
        failure = incidents[0].latest_observation.model_copy(
            update={
                "observation_id": "directory:concurrent",
                "observed_at": api_bundle.state._clock.now_utc(),
            }
        )
        BuyerSchemaMonitor(api_bundle.state).record(failure)
        return proof

    monkeypatch.setattr(probes, "revalidate", concurrent)
    api_bundle.state._clock.value += timedelta(seconds=61)
    DirectoryMetadataHttp.mode = "valid"
    failed = client.post(
        DETAIL + "/decisions",
        json=command(detail),
        headers={**steward, "Idempotency-Key": "directory-restore-concurrent"},
    )
    assert failed.status_code == 409, failed.text
    after = client.get(DETAIL, headers=steward).json()
    assert after["serving"]["state"] == "quarantined" and after["decisions"] == []

    class Directory:
        def discover(self, query, limit):
            raise AssertionError("Quarantine must be checked before local lookup")

    with pytest.raises(ContractViolation) as error:
        GatedCompanyDirectory(Directory(), CapabilityGate(api_bundle.state)).discover("isolated", 5)
    assert error.value.to_error_detail().code == "CAPABILITY_QUARANTINED"


def test_directory_success_cannot_escape_concurrent_gate_closure(api_bundle):
    class Gate:
        calls = 0

        def require(self, capability):
            assert capability == "company_directory"
            self.calls += 1
            if self.calls == 2:
                raise ContractViolation("closed", code="CAPABILITY_QUARANTINED")

    class Directory:
        def discover(self, query, limit):
            return {"items": ["must not escape"]}

        def lookup_candidate(self, candidate_id):
            return {"id": "must not escape"}

    for method, arguments in [("discover", ("isolated", 5)), ("lookup_candidate", ("candidate",))]:
        with pytest.raises(ContractViolation, match="closed"):
            getattr(GatedCompanyDirectory(Directory(), Gate()), method)(*arguments)
