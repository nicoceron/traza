"""Geo operational proof derives from actual retained artifacts, never source guesses."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from ops.runtime.source_operations import SourceOperationsIndex

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.geo_capabilities import GEO_CAPABILITY_IDS, GEO_LAYER_IDS
from cpdi_contracts.geo_city import GeoAcquisition
from cpdi_contracts.source_operations import CapabilityRuntime, MeaningContract
from cpdi_geography import (
    CityGeoService,
    CityLayerStore,
    FeatureStager,
    build_revision,
    layer_spec,
    layer_specs,
)


def retained(root):
    spec = layer_spec("bogota-census-2018")
    properties = {field.source: 0 for field in spec.fields}
    properties.update(COD_DANE_A="isolated-block", TP27_PERSO=20)
    feature = {
        "id": 1,
        "properties": properties,
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[-74.08, 4.61], [-74.079, 4.61], [-74.079, 4.611], [-74.08, 4.61]]],
        },
    }
    now = datetime(2026, 9, 30, 12, tzinfo=UTC)
    with FeatureStager(spec, root / "stage.parquet") as stager:
        stager.add([feature])
    manifest, built = build_revision(
        spec,
        staging=root / "stage.parquet",
        stager=stager,
        acquisition=GeoAcquisition(
            source_metadata_sha256="a" * 64,
            count_before=1,
            count_after=1,
            pages=1,
            page_receipts_sha256="b" * 64,
            retrieved_from=now - timedelta(minutes=1),
            retrieved_to=now,
        ),
        work=root / "build",
        scratch=root / "duck",
        memory_limit_mb=256,
        now=now,
    )
    CityLayerStore(root / "geo").publish(manifest, built)
    return manifest, CityGeoService(root / "geo", scratch=root / "serve", memory_limit_mb=256)


def test_code_owned_geo_binding_coverage_and_original_spec_hashes():
    assert set(GEO_LAYER_IDS) == {item.layer_id for item in layer_specs()}
    # Golden digest of all16 reviewed specifications at base fde8873. Controls
    # change serving state, never source meaning or retained revision hashes.
    assert (
        canonical_json_hash({s.layer_id: s.spec_sha256 for s in layer_specs()})
        == "45ccbce3a7bcb13c8360cebd41443ce1a6f82de9f8da4a31bd8721ecdca01917"
    )
    mappings = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "releases/native_stack_r1/data/ontology-mappings.json"
        ).read_text()
    )
    index = SourceOperationsIndex(ontology_coverage=SimpleNamespace(mappings=mappings))
    contracts = {
        item["mapping_id"]: MeaningContract.model_validate(item)
        for item in index.meaning_contracts()
    }
    for capability in GEO_CAPABILITY_IDS:
        contract = contracts[capability]
        assert contract.used_by == [capability]
        assert contract.contract_sha256 == canonical_json_hash(index.raw_contract(capability))
        missing = CapabilityRuntime.model_validate(index.capability(capability))
        assert not missing.configured and missing.gates[0].state == "not_evaluated"


def test_retained_proof_binds_manifest_spec_and_real_file_integrity(tmp_path):
    manifest, service = retained(tmp_path)
    index = SourceOperationsIndex(city_geo=service)
    capability = "geo:" + manifest.layer_id
    checked = CapabilityRuntime.model_validate(index.capability(capability))
    assert checked.configured
    assert checked.gates[0].code == "GEO_RETAINED_REVISION_VERIFIED"
    assert checked.gates[0].state == "passed"
    assert checked.sources[0].version == manifest.revision_id
    assert checked.runs == []
    assert checked.geo_refresh.accepted.manifest_sha256 == manifest.sha256
    assert checked.geo_refresh.attempts == []
    assert (
        checked.gates[1].state == "not_evaluated"
    )  # Historical2018 is not stale current population.
    missing = CapabilityRuntime.model_validate(index.capability("geo:bogota-buildings"))
    assert missing.gates[0].state == "failed"
    path = CityLayerStore(tmp_path / "geo").revision_dir(manifest.layer_id, manifest.revision_id)
    (path / "features.parquet").write_bytes(b"isolated corrupt retained bytes")
    broken = CapabilityRuntime.model_validate(index.capability(capability))
    assert broken.gates[0].state == "failed"
    assert broken.index_sha256 != checked.index_sha256
    assert broken.runs == []


def test_misbound_retained_manifest_cannot_emit_passed_gate_or_accepted_revision(tmp_path):
    manifest, _ = retained(tmp_path)
    for wrong in [
        manifest.model_copy(update={"layer_id": "bogota-buildings"}),
        manifest.model_copy(update={"spec_sha256": "f" * 64}),
    ]:
        service = SimpleNamespace(
            retained_manifest=lambda _, value=wrong: value, refresh_attempts=lambda _: []
        )
        result = CapabilityRuntime.model_validate(
            SourceOperationsIndex(city_geo=service).capability("geo:bogota-census-2018")
        )
        assert result.gates[0].state == "failed"
        assert result.geo_refresh.accepted is None
        assert result.sources[0].version is None
