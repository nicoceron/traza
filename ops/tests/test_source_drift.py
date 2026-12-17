"""Bounded producer quarantine with disposable HTTP fixtures and real P05/P03."""

import asyncio
import hashlib
import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest
from ops.runtime.opportunity_reads import OpportunityReads
from ops.runtime.source_drift import BuyerSchemaMonitor, revalidate_buyer_schema

from cpdi_app_state import SQLiteApplicationState
from cpdi_contracts import ContractViolation, ReadContext
from cpdi_contracts.opportunities import SOURCES, BuyerScope
from cpdi_source_socrata import buyer_schema_for_stage


class FakeHttp:
    mode = "schema"
    calls = 0
    requests: ClassVar[list] = []

    def __init__(self, registry, work, **kwargs):
        self.work = Path(work)

    async def fetch(self, request, context):
        type(self).calls += 1
        type(self).requests.append(request)
        if self.mode == "timeout":
            raise TimeoutError
        metadata = "/api/views/" in str(request.url)
        source = str(request.url).rsplit("/", 1)[-1].split(".")[0]
        stage = next(key for key, value in SOURCES.items() if value == source)
        payload = {
            "id": source,
            "licenseId": "CC_40_BY_SA",
            "rowsUpdatedAt": 123,
            "columns": [
                {"fieldName": key, "dataTypeName": kind}
                for key, kind in buyer_schema_for_stage(stage).items()
            ],
            "owner": {"untrusted": "metadata text must never enter incident state"},
        }
        if self.mode == "schema":
            payload["columns"][0]["dataTypeName"] = "unexpected"
        elif self.mode == "wrong_dataset":
            payload["id"] = "foreign-dataset"
        elif self.mode == "revision":
            payload["rowsUpdatedAt"] = self.calls
        body = (
            b"<html>Temporary access page</html>"
            if self.mode == "html"
            else json.dumps(payload if metadata else []).encode()
        )
        path = self.work / f"response-{self.calls}.json"
        path.write_bytes(body)
        return SimpleNamespace(
            observation=SimpleNamespace(
                status_code=503 if self.mode == "503" else 200,
                final_url=request.url,
                retrieved_at=datetime.now(UTC),
            ),
            classification="html" if self.mode == "html" else "expected_data",
            warning_codes=[],
            local_spool_path=path,
            size_bytes=len(body),
            sha256=SimpleNamespace(hex_digest=hashlib.sha256(body).hexdigest()),
        )

    async def close(self):
        pass


@pytest.fixture
def environment(tmp_path, monkeypatch):
    from ops.runtime import opportunity_reads, source_drift

    FakeHttp.calls, FakeHttp.requests, FakeHttp.mode = 0, [], "schema"
    monkeypatch.setattr(opportunity_reads, "ManagedHttpClient", FakeHttp)
    monkeypatch.setattr(source_drift, "ManagedHttpClient", FakeHttp)
    pepper = tmp_path / "pepper"
    pepper.write_bytes(b"isolated-pepper-" * 3)
    state = SQLiteApplicationState(
        tmp_path / "app.sqlite",
        pepper_file=pepper,
        clock=SimpleNamespace(now_utc=lambda: datetime.now(UTC)),
        id_factory=SimpleNamespace(new_uuid=lambda: str(uuid.uuid4())),
        production=False,
    )
    state.initialize()
    state.bootstrap_tenant("isolated", "isolated-admin")
    state.register_internal_service("source-monitor")
    reader = OpportunityReads(
        tmp_path / "buyer",
        scratch_root=tmp_path / "scratch",
        schema_monitor=BuyerSchemaMonitor(state),
    )
    return state, reader


def active(state):
    with state.read(ReadContext(trace_id="isolated-schema-read")) as session:
        return session.source_incidents.active("buyer_discovery")


def scope(term="isolated"):
    return BuyerScope(stage="plans", term=term, year=2025, limit=2)


@pytest.mark.parametrize("stage", list(SOURCES))
def test_real_producer_schema_failure_quarantines_only_its_bound_capability(environment, stage):
    state, reader = environment
    with pytest.raises(ContractViolation) as error:
        asyncio.run(reader.read(BuyerScope(stage=stage, term="isolated", year=2025, limit=2)))
    assert error.value.to_error_detail().code == "BUYER_SCHEMA_CHANGED"
    incidents = active(state)
    assert len(incidents) == 1
    assert incidents[0].incident.first_observation.source_id == SOURCES[stage]
    assert "metadata text" not in incidents[0].model_dump_json()
    assert list(reader.scratch.iterdir()) == []
    assert not list((reader.root / "objects").rglob("*.json"))
    with state.read(ReadContext(trace_id="isolated-gates")) as session:
        assert session.source_operations.serving_state("buyer_discovery").state == "quarantined"
        for capability in [
            "organization_lookup",
            "organization_screening",
            "company_directory",
            "decision_reads",
            "survey_reads",
        ]:
            assert session.source_operations.serving_state(capability).state == "active"


@pytest.mark.parametrize("failure", ["503", "timeout", "html", "wrong_dataset", "revision"])
def test_transport_access_and_revision_changes_never_automatically_quarantine(environment, failure):
    state, reader = environment
    FakeHttp.mode = failure
    with pytest.raises(ContractViolation):
        asyncio.run(reader.read(scope()))
    assert active(state) == []


def test_schema_probe_is_bounded_metered_and_never_publishes_a_serving_entry(environment):
    state, reader = environment
    with pytest.raises(ContractViolation):
        asyncio.run(reader.read(scope()))
    FakeHttp.mode = "valid"
    proof = asyncio.run(revalidate_buyer_schema(reader, active(state)))
    assert len(proof.sources) == 1
    assert all(request.query == [] for request in FakeHttp.requests)
    assert reader.cache.lookup(reader.cache_key(scope())) is None
    assert list(reader.scratch.iterdir()) == []
    snapshot = reader.cache.operations_snapshot(time.time())
    assert snapshot["attempts_last_day"] == 2
    assert any(item["status"] == "schema_validated" for item in snapshot["recent"])
    assert len(active(state)) == 1  # A successful probe alone never restores.


def test_incident_store_failure_cannot_turn_detected_drift_into_success(environment, monkeypatch):
    state, reader = environment

    def unavailable(_context):
        raise OSError("isolated unavailable application store")

    monkeypatch.setattr(state, "write", unavailable)
    with pytest.raises(ContractViolation) as failure:
        asyncio.run(reader.read(scope()))
    assert (
        failure.value.to_error_detail().details["cause_code"] == "SOURCE_INCIDENT_STORE_UNAVAILABLE"
    )
    assert reader.cache.lookup(reader.cache_key(scope())) is None
