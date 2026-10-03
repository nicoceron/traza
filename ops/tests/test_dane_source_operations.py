"""Operator evidence for the retained DANE projection is derived, positive and closed."""

import gzip
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from ops.runtime.source_operations import SourceOperationsIndex

from cpdi_contracts import ContractViolation, DependencyUnavailable
from cpdi_contracts.profile_briefs import PROJECTIONS
from cpdi_contracts.source_operations import CapabilityRuntime
from cpdi_geography import (
    DaneMarketProfileProvider,
    DivipolaReferenceLoader,
    GeographyReferenceService,
    GeometryService,
)

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "releases/native_stack_r1/data"
ARTIFACT = DATA / "dane-decision-backbone-2026-09-04.json.gz"
MAPPINGS = json.loads((DATA / "ontology-mappings.json").read_text())


def profiles(tmp_path, artifact=ARTIFACT):
    bundle = DivipolaReferenceLoader().load_json(
        DATA / "geography/divipola-observed-2024-12-30.json"
    )
    references = GeographyReferenceService(
        [bundle.version],
        list(bundle.units),
        identifiers=list(bundle.identifiers),
        boundary_fingerprints=dict(bundle.boundary_fingerprints),
    )
    return GeometryService(
        references,
        None,
        (),
        artifact_directory=tmp_path / "geography",
        publisher=None,
        metrics=DaneMarketProfileProvider(artifact),
    )


def runtime(index):
    return CapabilityRuntime.model_validate(index.capability("dane_profiles"))


def test_verified_projection_binds_exact_contracts_sources_and_honest_gates(tmp_path):
    index = SourceOperationsIndex(
        ontology_coverage=SimpleNamespace(mappings=MAPPINGS), dane_profiles=profiles(tmp_path)
    )
    value = runtime(index)
    assert value.configured is True and value.runs == []
    assert [(gate.gate, gate.state, gate.code) for gate in value.gates] == [
        ("schema", "passed", "DANE_RETAINED_PROFILE_VERIFIED"),
        ("freshness", "attention", "DANE_HISTORICAL_PROJECTION"),
        ("budget", "not_evaluated", "LOCAL_RETAINED_READ"),
    ]
    assert len(value.sources) == 10
    assert {item.source_identity for item in value.sources} == {
        "dane:departmental_gdp",
        "dane:departmental_gdp_activity",
        "dane:municipal_value_added",
        "dane:population_projections",
        "dane:cenu_business_units",
        "dane:departmental_poverty",
        "dane:labor_geih",
        "dane:ipc_city_series",
        "dane:ipc_snapshot",
        "dane:sipsa_wholesale",
    }
    assert [item.mapping_id for item in value.contracts] == [
        f"dane-aggregate:{key}" for key in PROJECTIONS
    ]
    assert all(item.used and item.kind == "source_extension" for item in value.contracts)
    users = {
        item["mapping_id"]: item["used_by"]
        for item in index.meaning_contracts()
        if "dane_profiles" in item["used_by"]
    }
    assert sorted(users) == sorted(f"dane-aggregate:{key}" for key in PROJECTIONS)
    assert all(used == ["dane_profiles"] for used in users.values())
    # The runtime hash is deterministic, so a fence can require the same proof.
    assert runtime(index).index_sha256 == value.index_sha256
    index.confirm_profile_restore(value)


def test_unconfigured_missing_contracts_or_changed_file_never_pass_schema(tmp_path):
    absent = runtime(SourceOperationsIndex(ontology_coverage=SimpleNamespace(mappings=MAPPINGS)))
    assert absent.configured is False
    assert (absent.gates[0].state, absent.gates[0].code) == ("not_evaluated", "NOT_CONFIGURED")
    without_ontology = SourceOperationsIndex(dane_profiles=profiles(tmp_path))
    with pytest.raises(DependencyUnavailable):
        without_ontology.profile_contracts()
    assert runtime(without_ontology).gates[0].state == "failed"
    partial = {
        **MAPPINGS,
        "source_extensions": [
            entry
            for entry in MAPPINGS["source_extensions"]
            if entry["mapping_id"] != "dane-aggregate:profile-dane-national-sipsa-pulse-v2"
        ],
    }
    with pytest.raises(DependencyUnavailable):
        SourceOperationsIndex(
            ontology_coverage=SimpleNamespace(mappings=partial)
        ).profile_contracts()
    artifact = tmp_path / "data" / ARTIFACT.name
    artifact.parent.mkdir()
    shutil.copyfile(ARTIFACT, artifact)
    index = SourceOperationsIndex(
        ontology_coverage=SimpleNamespace(mappings=MAPPINGS),
        dane_profiles=profiles(tmp_path, artifact),
    )
    verified = runtime(index)
    artifact.write_bytes(gzip.compress(gzip.decompress(ARTIFACT.read_bytes()), compresslevel=1))
    changed = runtime(index)
    assert (changed.gates[0].state, changed.gates[0].code) == (
        "failed",
        "PROFILE_BRIEF_SOURCE_UNAVAILABLE",
    )
    assert changed.index_sha256 != verified.index_sha256
    with pytest.raises(ContractViolation) as refused:
        index.confirm_profile_restore(verified)
    assert refused.value.to_error_detail().code == "CAPABILITY_RESTORE_EVIDENCE_REQUIRED"
