"""Typed cryptographic proof over isolated Geo artifacts; no authority in P14."""

import hashlib
import time

import pytest
from test_city_layers import block, publish

from cpdi_contracts import IntegrityFailure
from cpdi_geography import CityGeoService, CityLayerStore, layer_spec
from cpdi_geography.city_integrity import RetainedArtifactMismatch


def fixture(tmp_path):
    manifest = publish(tmp_path, [block(1, -74.08, 4.61, 50)])
    directory = CityLayerStore(tmp_path).revision_dir(manifest.layer_id, manifest.revision_id)
    return manifest, directory


def test_stable_same_size_mismatch_has_exact_evidence(tmp_path):
    manifest, directory = fixture(tmp_path)
    path = directory / "tiles.mbtiles"
    body = path.read_bytes()
    path.write_bytes(bytes([body[0] ^ 1]) + body[1:])
    with pytest.raises(RetainedArtifactMismatch) as detected:
        CityLayerStore.verify(manifest, directory)
    evidence = detected.value.evidence
    assert evidence.manifest_sha256 == manifest.sha256
    assert evidence.artifact == "tiles.mbtiles"
    assert evidence.expected_sha256 == manifest.tiles.sha256
    assert evidence.observed_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert evidence.bytes == len(body)


def test_mutation_during_digest_is_unstable_not_a_mismatch_incident(tmp_path, monkeypatch):
    manifest, directory = fixture(tmp_path)
    path = directory / "features.parquet"
    original = hashlib.sha256

    class ChangingDigest:
        def __init__(self):
            self.digest = original()

        def update(self, chunk):
            self.digest.update(chunk)
            path.write_bytes(b"x" * path.stat().st_size)

        def hexdigest(self):
            return self.digest.hexdigest()

    monkeypatch.setattr(hashlib, "sha256", ChangingDigest)
    with pytest.raises(IntegrityFailure) as detected:
        CityLayerStore.verify(manifest, directory)
    assert not isinstance(detected.value, RetainedArtifactMismatch)


def test_restore_proof_has_both_files_and_current_pointer_and_never_uses_cache(
    tmp_path, monkeypatch
):
    manifest, directory = fixture(tmp_path)
    service = CityGeoService(tmp_path, scratch=tmp_path / "query", memory_limit_mb=256)
    service.retained_manifest(manifest.layer_id)
    calls = []
    original = service._store.verify

    def verify(*args, **kwargs):
        calls.append(args[0].revision_id)
        return original(*args, **kwargs)

    monkeypatch.setattr(service._store, "verify", verify)
    proof = service.integrity_proof(manifest.layer_id, None, deadline=time.monotonic() + 5)
    assert calls == [manifest.revision_id]
    assert [f.artifact for f in proof.files] == ["features.parquet", "tiles.mbtiles"]
    assert proof.pointer_identity and proof.manifest_identity
    current = directory.parent.parent / "current.json"
    current.write_bytes(current.read_bytes())
    with pytest.raises(IntegrityFailure, match="before restoration"):
        service.confirm_integrity_proof(proof)


def test_corrupt_hazard_is_explicitly_unavailable_and_census_survives(tmp_path):
    manifest, _ = fixture(tmp_path)
    hazard = layer_spec("bogota-hazard-flood")
    zone = block(2, -74.08, 4.61, 0)
    zone["properties"] = {field.source: None for field in hazard.fields}
    zone["properties"][hazard.field(hazard.zone_category).source] = "Alta"
    related = publish(tmp_path, [zone], hazard)
    path = (
        CityLayerStore(tmp_path).revision_dir(hazard.layer_id, related.revision_id)
        / "features.parquet"
    )
    body = path.read_bytes()
    path.write_bytes(bytes([body[0] ^ 1]) + body[1:])
    observations = []

    def observe(evidence, confirm):
        confirm()
        observations.append(evidence)

    service = CityGeoService(
        tmp_path, scratch=tmp_path / "query", memory_limit_mb=256, integrity_observer=observe
    )
    selected = service.selection(manifest.layer_id, None, {})
    assert selected.count == 1
    assert selected.related_revisions == {}
    exposure = next(
        item for item in selected.distributions if item.name == f"exposure_{hazard.layer_id}"
    )
    assert exposure.items == [] and exposure.missing is None
    assert "integridad" in exposure.note
    assert [item.layer_id for item in observations] == [hazard.layer_id]
