"""Fixed HTTP metadata fixtures, actual P05 admission/quarantine, no live source."""

import asyncio
import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest
from ops.runtime.directory_schema_probe import DirectorySchemaProbes

from cpdi_app_state import SQLiteApplicationState
from cpdi_contracts import ContractViolation, MutationContext, ReadContext
from cpdi_source_socrata.company_directory import METADATA_URL, SCHEMA


class DirectoryMetadataHttp:
    mode = "valid"
    requests: ClassVar[list] = []
    callback = None

    def __init__(self, registry, work, **kwargs):
        self.work = Path(work)

    async def fetch(self, request, context):
        type(self).requests.append(request)
        if self.mode == "timeout":
            raise TimeoutError
        payload = {
            "id": "6cat-2gcs",
            "rowsUpdatedAt": 100,
            "viewLastModified": 101,
            "assetType": "dataset",
            "licenseId": "CC_40_BY_SA",
            "columns": [{"fieldName": key, "dataTypeName": value} for key, value in SCHEMA.items()],
            "untrusted": "private canary from provider must not be persisted",
        }
        if self.mode in {"schema", "partial", "redirect", "warning"}:
            payload["columns"][0]["dataTypeName"] = "changed"
        if self.mode == "wrong_dataset":
            payload["id"] = "another-dataset"
        if self.mode == "terms":
            payload["licenseId"] = "unreviewed-license"
        if self.mode == "revision":
            payload["rowsUpdatedAt"] = None
        body = b"<html>access page</html>" if self.mode == "html" else json.dumps(payload).encode()
        path = self.work / "response.json"
        path.write_bytes(body)
        if type(self).callback:
            type(self).callback()
        return SimpleNamespace(
            observation=SimpleNamespace(
                status_code=206 if self.mode == "partial" else 503 if self.mode == "503" else 200,
                final_url="https://www.datos.gov.co/api/views/other.json"
                if self.mode == "redirect"
                else request.url,
            ),
            classification="html" if self.mode == "html" else "expected_data",
            warning_codes=["UNEXPECTED"] if self.mode == "warning" else [],
            local_spool_path=path,
            size_bytes=len(body),
            sha256=SimpleNamespace(
                hex_digest="f" * 64 if self.mode == "hash" else hashlib.sha256(body).hexdigest()
            ),
        )

    async def close(self):
        pass


@pytest.fixture
def environment(tmp_path, monkeypatch):
    from ops.runtime import directory_schema_probe

    DirectoryMetadataHttp.requests, DirectoryMetadataHttp.mode, DirectoryMetadataHttp.callback = (
        [],
        "valid",
        None,
    )
    monkeypatch.setattr(directory_schema_probe, "ManagedHttpClient", DirectoryMetadataHttp)
    pepper = tmp_path / "pepper"
    pepper.write_bytes(b"isolated-directory-pepper-" * 3)
    clock = SimpleNamespace(value=datetime.now(UTC))
    clock.now_utc = lambda: clock.value
    state = SQLiteApplicationState(
        tmp_path / "app.sqlite",
        pepper_file=pepper,
        clock=clock,
        id_factory=SimpleNamespace(new_uuid=lambda: str(uuid.uuid4())),
        production=False,
    )
    state.initialize()
    state.bootstrap_tenant("isolated", "isolated-admin")
    state.register_internal_service("source-monitor")
    context = MutationContext(
        trace_id="isolated-probe",
        principal_id="isolated-admin",
        tenant_id="isolated",
        purpose_code="source_operations",
        idempotency_key="isolated-directory-probe",
    )
    return state, DirectorySchemaProbes(state, clock), context, clock


def active(state):
    with state.read(ReadContext(trace_id="directory-probe-check")) as session:
        return session.source_incidents.active("company_directory")


def test_fixed_probe_failure_closes_directory_only_and_same_key_never_fetches_again(environment):
    state, probes, context, _ = environment
    DirectoryMetadataHttp.mode = "schema"
    result = asyncio.run(probes.execute(context))
    assert result.result.state == "drift" and len(active(state)) == 1
    assert result.result.incident == active(state)[0].incident
    assert "private canary" not in result.model_dump_json()
    assert len(DirectoryMetadataHttp.requests) == 1
    request = DirectoryMetadataHttp.requests[0]
    assert str(request.url) == METADATA_URL and request.query == []
    assert request.max_response_bytes == 2_000_000
    assert asyncio.run(probes.execute(context)) == result
    assert len(DirectoryMetadataHttp.requests) == 1
    with state.read(ReadContext(trace_id="directory-probe-gates")) as session:
        assert session.source_operations.serving_state("company_directory").state == "quarantined"
        assert session.source_operations.serving_state("buyer_discovery").state == "active"


@pytest.mark.parametrize(
    "mode",
    [
        "partial",
        "redirect",
        "warning",
        "wrong_dataset",
        "terms",
        "revision",
        "html",
        "503",
        "timeout",
        "hash",
    ],
)
def test_only_verified_exact_200_metadata_schema_errors_can_quarantine(environment, mode):
    state, probes, context, _ = environment
    DirectoryMetadataHttp.mode = mode
    result = asyncio.run(probes.execute(context))
    assert result.result.state == "failed" and result.result.error_code
    assert active(state) == []
    assert asyncio.run(probes.execute(context)) == result
    assert len(DirectoryMetadataHttp.requests) == 1


def test_healthy_probe_does_not_restore_but_exact_incident_bound_proof_is_available(environment):
    state, probes, context, clock = environment
    DirectoryMetadataHttp.mode = "schema"
    asyncio.run(probes.execute(context))
    clock.value += timedelta(seconds=61)
    DirectoryMetadataHttp.mode = "valid"
    healthy = asyncio.run(
        probes.execute(context.model_copy(update={"idempotency_key": "healthy-probe"}))
    )
    assert healthy.result.state == "verified" and len(active(state)) == 1
    clock.value += timedelta(seconds=61)
    proof = asyncio.run(
        probes.revalidate(
            context.model_copy(update={"idempotency_key": "restore-probe"}), active(state)
        )
    )
    with state.read(ReadContext(trace_id="directory-probe-proof")) as session:
        assert session.source_incidents.validate_restore("company_directory", proof) == active(
            state
        )
    assert len(active(state)) == 1


def test_missing_monitor_and_revoked_requester_fail_before_source_fetch(environment):
    state, probes, context, _ = environment
    with state._database.connection() as db:
        db.execute("UPDATE identity_principal SET active=0 WHERE principal_id='source-monitor'")
    with pytest.raises(ContractViolation) as error:
        asyncio.run(probes.execute(context))
    assert error.value.to_error_detail().code == "SOURCE_MONITOR_UNAVAILABLE"
    assert DirectoryMetadataHttp.requests == []


def test_revocation_during_io_hides_reply_but_retains_authoritative_drift(environment):
    state, probes, context, _ = environment
    DirectoryMetadataHttp.mode = "schema"

    def revoke():
        with state._database.connection() as db:
            db.execute("UPDATE identity_principal SET active=0 WHERE principal_id='isolated-admin'")

    DirectoryMetadataHttp.callback = revoke
    with pytest.raises(ContractViolation):
        asyncio.run(probes.execute(context))
    assert len(active(state)) == 1
    with state._database.connection() as db:
        assert db.execute("SELECT count(*) FROM source_schema_probe_result").fetchone()[0] == 1
