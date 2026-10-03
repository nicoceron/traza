"""Normal secretless acquisition retains only positive, exact structural facts."""

import asyncio
import hashlib
import json
import os
import selectors
import signal
import subprocess
import sys
from pathlib import Path
from typing import ClassVar

import httpx
import pytest
from ops.runtime import geo_city
from test_geo_city import FIELDS, FakeArcGis, _publish, feature

from cpdi_contracts import ContractViolation, canonical_json_hash
from cpdi_contracts.geo_refresh import GeoMetadataObservation, GeoRefreshRecord
from cpdi_geography import CityLayerStore, CityRefreshJournal, layer_spec
from cpdi_ingest import ManagedHttpClient

LAYER = "bogota-buildings"
ROOT = Path(__file__).resolve().parents[2]


class StructuralTransport(FakeArcGis):
    fault = "missing"
    instances: ClassVar[list] = []

    def __init__(self, registry, spool, **kwargs):
        spool.mkdir(parents=True, exist_ok=True)
        super().__init__(spool, [1])
        self.metadata_calls = 0
        self.responses = []
        self.instances.append(self)

    async def fetch(self, request, context):
        fetched = await super().fetch(request, context)
        if str(request.url) != layer_spec(LAYER).source.service_url:
            return fetched
        assert request.max_response_bytes == 2_000_000
        self.metadata_calls += 1
        payload = json.loads(fetched.local_spool_path.read_bytes())
        fault = self.fault
        if fault == "missing" or (fault == "after_missing" and self.metadata_calls > 1):
            payload["fields"] = [f for f in payload["fields"] if f["name"] != "CONALTURA"]
        elif fault == "geometry":
            payload["geometryType"] = "esriGeometryPolyline"
        elif fault == "after_optional" and self.metadata_calls > 1:
            payload["fields"].append({"name": "OPTIONAL_NEW", "type": "esriFieldTypeString"})
        elif fault == "duplicate_fields":
            payload["fields"].append(payload["fields"][0])
        elif fault == "partial_fields":
            payload["fields"][0].pop("type")
        elif fault == "bad_field":
            payload["fields"][0] = None
        elif fault == "wrong_id":
            payload["id"] = 1
        elif fault == "bool_id":
            payload["id"] = False
        elif fault == "absent_id":
            payload.pop("id")
        elif fault == "unknown_geometry":
            payload["geometryType"] = "not-geometry"
        elif fault == "oid_invalid":
            payload["objectIdField"] = "NOT_PRESENT"
        elif fault == "error_envelope":
            payload = {"error": {"code": 500, "message": "No classification from this text"}}
        elif fault == "http":
            fetched.observation.status_code = 429
        elif fault == "classification":
            fetched.classification = "html_login"
        elif fault == "final_url":
            fetched.observation.final_url = "https://other.test/0?f=json"
        elif fault == "request_url":
            fetched.observation.request_url = "https://other.test/0?f=json"
        elif fault == "warning":
            fetched.warning_codes = ["TEST_WARNING"]
        elif fault == "redirect":
            fetched.observation.redirect_chain = [object()]
        raw = json.dumps(payload).encode()
        if fault == "duplicate_json":
            raw = raw[:-1] + b',"fields":[]}'
        elif fault == "invalid_json":
            raw = b"not json"
        elif fault == "non_json_constant":
            raw = raw[:-1] + b',"unknown":NaN}'
        fetched.local_spool_path.write_bytes(raw)
        fetched.size_bytes = len(raw)
        fetched.sha256.hex_digest = hashlib.sha256(raw).hexdigest()
        if fault == "digest":
            fetched.sha256.hex_digest = "0" * 64
        elif fault == "size":
            fetched.size_bytes = 2_000_001
        self.responses.append((fetched.sha256.hex_digest, len(raw)))
        return fetched

    async def close(self):
        pass


@pytest.fixture
def retained(tmp_path):
    root = tmp_path / "geo"
    _publish(root, LAYER, [feature(1)])
    other = feature(1)
    spec = layer_spec("bogota-land-value-2026")
    other["properties"] = {field.source: 1 for field in spec.fields}
    _publish(root, spec.layer_id, [other])
    return root


@pytest.mark.parametrize("fault", ["missing", "geometry", "after_missing"])
def test_normal_refresh_retains_bound_structure_without_changing_accepted(
    retained, monkeypatch, fault
):
    before = {
        s.layer_id: CityLayerStore(retained).current(s.layer_id)
        for s in [layer_spec(LAYER), layer_spec("bogota-land-value-2026")]
    }
    monkeypatch.setattr(StructuralTransport, "fault", fault)
    monkeypatch.setattr(geo_city, "ManagedHttpClient", StructuralTransport)
    with pytest.raises(geo_city.GeoMetadataIncompatible) as failure:
        asyncio.run(geo_city.refresh(retained, LAYER, 60, 256))
    journal = CityRefreshJournal(retained)
    outcome = journal.attempts(LAYER)[0]
    records = journal.records(LAYER, outcome.run_id)
    assert [r.phase for r in records] == ["admitted", "observed", "interrupted"]
    assert records[1].source_observation == outcome.source_observation == failure.value.observation
    observation = outcome.source_observation
    assert observation.spec_sha256 == layer_spec(LAYER).spec_sha256
    assert (
        observation.response_sha256,
        observation.response_bytes,
    ) == StructuralTransport.instances[-1].responses[-1]
    assert observation.source_url == layer_spec(LAYER).source.service_url
    assert observation.missing_fields == ([] if fault == "geometry" else ["CONALTURA"])
    assert outcome.candidate is None
    for layer, manifest in before.items():
        assert CityLayerStore(retained).current(layer) == manifest
    assert not list((retained / ".staging").iterdir())
    count = len(StructuralTransport.instances)
    with CityRefreshJournal(retained).locked() as locked:
        assert locked.reconcile(LAYER, outcome.run_id) == outcome
    assert len(StructuralTransport.instances) == count


@pytest.mark.parametrize(
    "fault",
    [
        "duplicate_fields",
        "partial_fields",
        "bad_field",
        "wrong_id",
        "bool_id",
        "absent_id",
        "unknown_geometry",
        "oid_invalid",
        "error_envelope",
        "http",
        "classification",
        "final_url",
        "request_url",
        "warning",
        "redirect",
        "duplicate_json",
        "invalid_json",
        "non_json_constant",
        "digest",
        "size",
        "after_optional",
    ],
)
def test_uncertain_or_unreviewed_metadata_never_becomes_a_structural_observation(
    tmp_path, monkeypatch, fault
):
    monkeypatch.setattr(StructuralTransport, "fault", fault)
    monkeypatch.setattr(geo_city, "ManagedHttpClient", StructuralTransport)
    with pytest.raises(ContractViolation) as failure:
        asyncio.run(geo_city.refresh(tmp_path, LAYER, 60, 256))
    assert not isinstance(failure.value, geo_city.GeoMetadataIncompatible)
    outcome = CityRefreshJournal(tmp_path).attempts(LAYER)[0]
    assert outcome.phase == "interrupted" and outcome.source_observation is None
    assert len(CityRefreshJournal(tmp_path).records(LAYER, outcome.run_id)) == 2
    assert not (tmp_path / LAYER / "current.json").exists()


def test_historical_refresh_hashes_remain_byte_exact():
    old = {
        "schema_version": "city-geo-refresh/1",
        "run_id": "geo-bogota-buildings-123456789abc",
        "layer_id": LAYER,
        "spec_sha256": "a" * 64,
        "started_at": "2026-10-02T12:00:00Z",
        "recorded_at": "2026-10-02T12:01:00Z",
        "phase": "interrupted",
        "prior": None,
        "candidate": None,
        "previous_sha256": "b" * 64,
        "code": "GEO_SOURCE_HTTP_INVALID",
    }
    record = {**old, "sha256": canonical_json_hash(old)}
    assert GeoRefreshRecord.model_validate(record).model_dump(mode="json") == record


@pytest.mark.parametrize(
    "fault,typed",
    [
        ("missing", True),
        ("geometry", True),
        ("http", False),
        ("error", False),
        ("duplicate", False),
    ],
)
def test_actual_p07_transport_and_receipt_contract_reaches_the_normal_refresh(
    tmp_path, monkeypatch, fault, typed
):
    """Mock only the wire and resolver; retain P07 status/classification/receipt ownership."""
    spec = layer_spec(LAYER)
    payload = {
        "id": 0,
        "fields": list(FIELDS),
        "maxRecordCount": 2000,
        "geometryType": "esriGeometryPolygon",
        "objectIdField": "OBJECTID",
        "advancedQueryCapabilities": {"supportsOrderBy": True},
    }
    if fault == "missing":
        payload["fields"] = [f for f in payload["fields"] if f["name"] != "CONALTURA"]
    elif fault == "geometry":
        payload["geometryType"] = "esriGeometryPolyline"
    elif fault == "error":
        payload = {"error": {"code": 500}}
    elif fault == "duplicate":
        payload["fields"].append(payload["fields"][0])
    requests, clients = [], []

    def wire(request):
        requests.append(str(request.url))
        assert str(request.url) == spec.source.service_url + "?f=json"
        return httpx.Response(404 if fault == "http" else 200, json=payload)

    async def resolver(host):
        return ["93.184.216.34"]

    def factory(registry, spool, **kwargs):
        client = httpx.AsyncClient(transport=httpx.MockTransport(wire), follow_redirects=False)
        clients.append(client)
        return ManagedHttpClient(registry, spool, client=client, resolver=resolver, **kwargs)

    monkeypatch.setattr(geo_city, "ManagedHttpClient", factory)

    async def run():
        try:
            with pytest.raises(ContractViolation) as failure:
                await geo_city.refresh(tmp_path, LAYER, 60, 256)
            assert isinstance(failure.value, geo_city.GeoMetadataIncompatible) is typed
        finally:
            for client in clients:
                await client.aclose()

    asyncio.run(run())
    assert len(requests) == 1
    outcome = CityRefreshJournal(tmp_path).attempts(LAYER)[0]
    assert (outcome.source_observation is not None) is typed
    assert outcome.phase == "interrupted"


def test_observation_envelope_is_bounded_and_rejects_subject_code_and_fact_mismatch(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(geo_city, "ManagedHttpClient", StructuralTransport)
    with pytest.raises(geo_city.GeoMetadataIncompatible):
        asyncio.run(geo_city.refresh(tmp_path, LAYER, 60, 256))
    outcome = CityRefreshJournal(tmp_path).attempts(LAYER)[0]
    raw = outcome.source_observation.model_dump(mode="json")
    for change in [
        {"run_id": "geo-bogota-crashes-123456789abc"},
        {"source_layer_id": 1},
        {"missing_fields": []},
        {"code": "GEO_SOURCE_GEOMETRY_CHANGED"},
        {"expected_schema_sha256": "e" * 64},
    ]:
        with pytest.raises(ValueError):
            GeoMetadataObservation.model_validate({**raw, **change})
    names = ["F" + str(n).zfill(3) + "x" * 60 for n in range(64)]
    expected = {"required_fields": names, "geometry_type": "esriGeometryPolygon"}
    raw.update(
        expected=expected,
        expected_schema_sha256=canonical_json_hash(expected),
        missing_fields=names,
        source_url="https://example.test/" + "x" * (2048 - len("https://example.test/") - 2) + "/0",
    )
    observation = GeoMetadataObservation.model_validate(raw)
    signed = GeoRefreshRecord.sign(
        **{**outcome.model_dump(mode="json", exclude={"sha256"}), "source_observation": observation}
    )
    assert len(signed.model_dump_json().encode()) < 16_384


WORKER = r"""
import importlib.util,json,signal,sys
from pathlib import Path
from ops.runtime import geo_city
from cpdi_geography import CityRefreshJournal
sys.path.insert(0,'ops/tests')
from test_geo_upstream import StructuralTransport
geo_city.ManagedHttpClient=StructuralTransport
original=CityRefreshJournal._write
def barrier(self,record,filename):
    value=original(self,record,filename)
    if record.phase=='observed':
        print(json.dumps({'run':record.run_id}),flush=True)
        signal.pause()
    return value
CityRefreshJournal._write=barrier
args=['refresh','--root',sys.argv[1],'--layer','bogota-buildings',
      '--memory-mb','256','--deadline-seconds','60']
raise SystemExit(geo_city.main(args))
"""


def test_sigkill_after_durable_observation_reconciles_without_fetch(retained, monkeypatch):
    prior = CityLayerStore(retained).current(LAYER)
    process = subprocess.Popen(
        [sys.executable, "-c", WORKER, str(retained)],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            assert selector.select(45), "worker did not reach durable observation"
            line = process.stdout.readline()
        assert line, process.stderr.read() if process.poll() is not None else "worker missing"
        run = json.loads(line)["run"]
        observed = CityRefreshJournal(retained).attempts(LAYER)[0]
        assert observed.phase == "observed" and observed.run_id == run
        with pytest.raises(ContractViolation):
            with CityRefreshJournal(retained).locked():
                pytest.fail("live writer admitted")
        os.kill(process.pid, signal.SIGKILL)
        assert process.wait(timeout=10) == -signal.SIGKILL
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
        process.stdout.close()
        process.stderr.close()

    class NoFetch:
        def __init__(self, *args, **kwargs):
            pytest.fail("reconciliation must not fetch")

    monkeypatch.setattr(geo_city, "ManagedHttpClient", NoFetch)
    assert (
        geo_city.main(["reconcile", "--root", str(retained), "--layer", LAYER, "--run-id", run])
        == 0
    )
    terminal = CityRefreshJournal(retained).attempts(LAYER)[0]
    assert (
        terminal.phase == "interrupted"
        and terminal.source_observation == observed.source_observation
    )
    assert terminal.previous_sha256 == observed.sha256
    assert CityLayerStore(retained).current(LAYER) == prior
    with CityRefreshJournal(retained).locked() as journal:
        assert journal.reconcile(LAYER, run) == terminal


@pytest.mark.parametrize("damage", ["missing", "partial", "extra", "wrong_source"])
def test_observation_chain_damage_never_synthesizes_a_generic_outcome(
    tmp_path, monkeypatch, damage
):
    monkeypatch.setattr(geo_city, "ManagedHttpClient", StructuralTransport)
    with pytest.raises(geo_city.GeoMetadataIncompatible):
        asyncio.run(geo_city.refresh(tmp_path, LAYER, 60, 256))
    outcome = CityRefreshJournal(tmp_path).attempts(LAYER)[0]
    base = tmp_path / ".refresh-runs" / LAYER / outcome.run_id
    path = base / "observation.json"
    if damage == "missing":
        path.unlink()
    elif damage == "partial":
        path.write_text("{")
    elif damage == "extra":
        (base / ".refresh-write-interrupted").write_text("{")
    else:
        raw = json.loads(path.read_text())
        raw["source_observation"]["source_url"] = "https://wrong.test/0"
        raw["sha256"] = canonical_json_hash({k: v for k, v in raw.items() if k != "sha256"})
        path.write_text(json.dumps(raw))
    terminal_before = (base / "outcome.json").read_bytes()
    with CityRefreshJournal(tmp_path).locked() as journal, pytest.raises(ContractViolation):
        journal.reconcile(LAYER, outcome.run_id)
    assert (base / "outcome.json").read_bytes() == terminal_before
