"""Real local refresh subprocesses with synthetic P07 transport only."""

import asyncio
import json
import os
import selectors
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from ops.runtime import geo_city
from test_geo_city import _publish, feature

from cpdi_contracts import ContractViolation
from cpdi_geography import CityLayerStore, CityRefreshJournal, layer_spec

LAYER = "bogota-buildings"
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def retained(tmp_path):
    root = tmp_path / "geo"
    _publish(root, LAYER, [feature(1)])
    other = feature(1)
    other["properties"] = {field.source: 1 for field in layer_spec("bogota-land-value-2026").fields}
    _publish(root, "bogota-land-value-2026", [other])
    return root


WORKER = r"""
import importlib.util,json,signal,sys,os
from pathlib import Path
from ops.runtime import geo_city
from cpdi_geography import CityRefreshJournal
root=Path(sys.argv[1]); phase=sys.argv[2]
spec=importlib.util.spec_from_file_location('fixture', 'ops/tests/test_geo_city.py')
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
class Transport(fixture.FakeArcGis):
    def __init__(self, registry, spool, **kwargs):
        spool.mkdir(parents=True,exist_ok=True)
        super().__init__(spool,[1,2])
    async def fetch(self,request,context):
        with (root/'source-requests').open('a') as out: out.write('fetch\n')
        return await super().fetch(request,context)
    async def close(self): pass
geo_city.ManagedHttpClient=Transport
original=os.replace
def barrier(source,target):
    if Path(target).name=='current.json':
        if phase=='after': original(source,target)
        print(json.dumps({'barrier':phase}),flush=True)
        signal.pause()
    return original(source,target)
os.replace=barrier
raise SystemExit(geo_city.main(['refresh','--root',str(root),'--layer','bogota-buildings',
                               '--memory-mb','256','--deadline-seconds','60']))
"""
RECONCILE = r"""
import sys
from ops.runtime import geo_city
class NoSource:
    def __init__(self,*args,**kwargs): raise AssertionError('reconcile acquired source')
geo_city.ManagedHttpClient=NoSource
raise SystemExit(geo_city.main(sys.argv[1:]))
"""


@pytest.mark.parametrize("phase,expected", [("before", "interrupted"), ("after", "published")])
def test_real_sigkill_reconciles_exact_pointer_without_acquiring_again(
    retained, phase, expected, capsys
):
    store = CityLayerStore(retained)
    prior = store.current(LAYER)
    unaffected = store.current("bogota-land-value-2026")
    process = subprocess.Popen(
        [sys.executable, "-c", WORKER, str(retained), phase],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            assert selector.select(45), "refresh did not reach the publication barrier"
            line = process.stdout.readline()
        assert line, process.stderr.read() if process.poll() is not None else "worker stopped"
        assert json.loads(line) == {"barrier": phase}
        journal = CityRefreshJournal(retained)
        pending = journal.attempts(LAYER)[0]
        assert pending.phase == "prepared"
        with pytest.raises(ContractViolation, match="active"):
            with CityRefreshJournal(retained).locked():
                pytest.fail("concurrent writer admitted")
        assert geo_city.main(["refresh", "--root", str(retained), "--layer", LAYER]) == 2
        assert json.loads(capsys.readouterr().out) == {
            "status": "rejected",
            "code": "GEO_REFRESH_RUNNING",
        }
        os.kill(process.pid, signal.SIGKILL)
        assert process.wait(timeout=10) == -signal.SIGKILL
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
        process.stdout.close()
        process.stderr.close()
    requests = (retained / "source-requests").read_bytes()
    with CityRefreshJournal(retained).locked() as journal:
        with pytest.raises(ContractViolation) as blocked:
            journal.admit(LAYER)
        assert blocked.value.to_error_detail().code == "GEO_REFRESH_RECONCILE_REQUIRED"
    args = [
        sys.executable,
        "-c",
        RECONCILE,
        "reconcile",
        "--root",
        str(retained),
        "--layer",
        LAYER,
        "--run-id",
        pending.run_id,
    ]
    first = subprocess.run(args, cwd=ROOT, check=True, capture_output=True, text=True, timeout=20)
    second = subprocess.run(args, cwd=ROOT, check=True, capture_output=True, text=True, timeout=20)
    outcome = json.loads(first.stdout)
    assert outcome["phase"] == expected and first.stdout == second.stdout
    assert (retained / "source-requests").read_bytes() == requests
    assert journal.attempts(LAYER)[0].sha256 == outcome["sha256"]
    assert store.current(LAYER).sha256 == (
        prior.sha256 if phase == "before" else pending.candidate.manifest_sha256
    )
    assert store.current("bogota-land-value-2026") == unaffected
    assert store.manifest(LAYER, prior.revision_id) == prior


def test_failure_receipt_survives_restart_and_does_not_replace_accepted(retained, monkeypatch):
    old = CityLayerStore(retained).current(LAYER)

    class Unavailable:
        def __init__(self, *args, **kwargs):
            raise ContractViolation("isolated outage", code="GEO_SOURCE_HTTP_INVALID")

    monkeypatch.setattr(geo_city, "ManagedHttpClient", Unavailable)
    with pytest.raises(ContractViolation):
        asyncio.run(geo_city.refresh(retained, LAYER, 60, 256))
    receipt = CityRefreshJournal(retained).attempts(LAYER)[0]
    assert receipt.phase == "interrupted" and receipt.code == "GEO_SOURCE_HTTP_INVALID"
    assert receipt.prior.manifest_sha256 == old.sha256 and receipt.candidate is None
    assert CityLayerStore(retained).current(LAYER) == old


def test_tampered_chain_and_third_pointer_refuse_reconcile(retained):
    with CityRefreshJournal(retained).locked() as journal:
        admission = journal.admit(LAYER)
        _publish(retained, LAYER, [feature(2)])
        with pytest.raises(ContractViolation) as failure:
            journal.reconcile(LAYER, admission.run_id)
        assert failure.value.to_error_detail().code == "GEO_REFRESH_POINTER_AMBIGUOUS"
    path = retained / ".refresh-runs" / LAYER / admission.run_id / "admission.json"
    value = json.loads(path.read_text())
    value["prior"]["manifest_sha256"] = "f" * 64
    path.write_text(json.dumps(value))
    with pytest.raises(ContractViolation):
        CityRefreshJournal(retained).attempts(LAYER)


def test_journal_is_bounded_and_refuses_path_substitution(retained, monkeypatch):
    monkeypatch.setattr(CityRefreshJournal, "MAX_ATTEMPTS", 1)
    with CityRefreshJournal(retained).locked() as journal:
        admitted = journal.admit(LAYER)
        journal.reconcile(LAYER, admitted.run_id)
        with pytest.raises(ContractViolation) as exhausted:
            journal.admit(LAYER)
        assert exhausted.value.to_error_detail().code == "GEO_REFRESH_CAPACITY"
    base = retained / ".refresh-runs" / LAYER
    moved = base.with_name("retained-original")
    base.rename(moved)
    base.symlink_to(moved, target_is_directory=True)
    with pytest.raises(ContractViolation):
        CityRefreshJournal(retained).attempts(LAYER)


def test_corrupt_prepared_candidate_never_reconciles_as_published(retained):
    import shutil

    from cpdi_contracts.geo_city import GeoLayerManifest

    store = CityLayerStore(retained)
    with CityRefreshJournal(retained).locked() as journal:
        admission = journal.admit(LAYER)
        another = retained.parent / "candidate-source"
        _publish(another, LAYER, [feature(2)])
        manifest = CityLayerStore(another).current(LAYER)
        built = retained / ".candidate"
        shutil.copytree(CityLayerStore(another).revision_dir(LAYER, manifest.revision_id), built)
        prepared = journal.prepare(admission, manifest, built)
        store.publish(manifest, built)
        artifact = store.features_path(manifest)
        original = artifact.read_bytes()
        artifact.write_bytes(bytes([original[0] ^ 1]) + original[1:])
        with pytest.raises(ContractViolation):
            journal.reconcile(LAYER, prepared.run_id)
        assert journal.attempts(LAYER)[0].phase == "prepared"
        artifact.write_bytes(original)
        # A correctly signed third manifest is still the wrong prepared identity.
        body = manifest.model_dump(mode="json", exclude={"sha256"})
        body["method_notes"] = ["Different test-only retained meaning"]
        changed = GeoLayerManifest.sign(body)
        path = store.revision_dir(LAYER, manifest.revision_id) / "manifest.json"
        path.write_text(changed.model_dump_json())
        with pytest.raises(ContractViolation):
            journal.reconcile(LAYER, prepared.run_id)


def test_built_manifest_substitution_refuses_before_pointer_change(retained):
    import shutil

    store = CityLayerStore(retained)
    prior = store.current(LAYER)
    another = retained.parent / "candidate-source"
    _publish(another, LAYER, [feature(2)])
    candidate = CityLayerStore(another).current(LAYER)
    built = retained / ".candidate"
    shutil.copytree(CityLayerStore(another).revision_dir(LAYER, candidate.revision_id), built)
    (built / "manifest.json").write_text(prior.model_dump_json())
    with pytest.raises(ContractViolation):
        store.publish(candidate, built)
    assert store.current(LAYER) == prior
    assert not store.revision_dir(LAYER, candidate.revision_id).exists()
