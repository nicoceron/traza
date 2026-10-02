"""The operator index derives sources, runs and gates from producers, approving nothing."""

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from ops.runtime.source_operations import SourceOperationsIndex

from cpdi_app_state import PublicReadCache
from cpdi_contracts import ContractViolation, ObjectRef, canonical_json_hash
from cpdi_contracts.source_operations import CapabilityRuntime, MeaningContract

ROOT = Path(__file__).resolve().parents[2]
MAPPINGS = json.loads((ROOT / "releases/native_stack_r1/data/ontology-mappings.json").read_text())


def reference():
    return ObjectRef.model_validate(
        {
            "bucket": "isolated",
            "key": "projections/test.json",
            "sha256": {"algorithm": "sha256", "hex_digest": "a" * 64},
            "size_bytes": 1,
            "content_type": "application/json",
        }
    )


def test_real_registry_binds_used_contracts_by_producer_version_only():
    index = SourceOperationsIndex(ontology_coverage=SimpleNamespace(mappings=MAPPINGS))
    contracts = {
        item["mapping_id"]: MeaningContract.model_validate(item)
        for item in (index.meaning_contracts())
    }
    assert len(contracts) == 1 + 16 + sum(
        len(MAPPINGS[key]) for key in ("mappings", "source_extensions", "source_semantic_contracts")
    )
    assert contracts["ofac-organization-names/1"].used_by == ["organization_screening"]
    assert contracts["supersoc-organization-lookup/1"].used_by == ["organization_lookup"]
    # Same source, different meaning: the blocked finance contract is related, not used.
    assert contracts["finance-semantics/6cat-2gcs/20260908-v1"].used_by == []
    assert contracts["secop2-buyer-contract-aggregates/1"].used_by == ["decision_reads"]
    lookup = CapabilityRuntime.model_validate(index.capability("organization_lookup"))
    assert {(item.mapping_id, item.used) for item in lookup.contracts} == {
        ("supersoc-organization-lookup/1", True),
        ("finance-semantics/6cat-2gcs/20260908-v1", False),
        ("supersoc-company-directory/1", False),
    }
    assert [gate.code for gate in lookup.gates] == ["NOT_CONFIGURED"] * 3
    assert lookup.configured is False and lookup.runs == []
    raw = index.raw_contract("ofac-organization-names/1")
    assert contracts["ofac-organization-names/1"].contract_sha256 == canonical_json_hash(raw)
    with pytest.raises(ContractViolation):
        index.raw_contract("not-a-contract")


def test_runs_and_gates_come_from_retained_receipts(tmp_path):
    cache = PublicReadCache(tmp_path / "cache.sqlite")
    now = time.time()
    cache.reserve("key-a", "buyer-first", now - 7200, 10, 1_000)
    cache.commit("key-a", "buyer-first", now - 7200, reference())
    cache.account("buyer-first", 7)
    cache.reserve("key-b", "buyer-second", now - 60, 10, 1_000)
    cache.fail("buyer-second", "BUYER_SCHEMA_CHANGED")
    index = SourceOperationsIndex(
        opportunity_reads=SimpleNamespace(cache=cache),
        ontology_coverage=SimpleNamespace(mappings=MAPPINGS),
        now=lambda: now,
    )
    value = CapabilityRuntime.model_validate(index.capability("buyer_discovery"))
    assert [(run.run_id, run.status, run.code) for run in value.runs] == [
        ("buyer-second", "failed", "BUYER_SCHEMA_CHANGED"),
        ("buyer-first", "succeeded", None),
    ]
    assert value.runs[1].retained_bytes == 7
    gates = {gate.gate: gate for gate in value.gates}
    assert (gates["schema"].state, gates["schema"].code) == ("failed", "BUYER_SCHEMA_CHANGED")
    assert gates["freshness"].state == "passed"
    assert gates["budget"].code == "WITHIN_BUDGET"
    assert {item.source_identity for item in value.sources} == {
        "www.datos.gov.co:9sue-ezhx",
        "www.datos.gov.co:p6dx-8zbt",
        "www.datos.gov.co:jbjy-vk9h",
    }
    again = CapabilityRuntime.model_validate(index.capability("buyer_discovery"))
    assert again.index_sha256 == value.index_sha256


def test_directory_status_files_are_bounded_and_failures_keep_their_code(tmp_path):
    (tmp_path / "refresh-status.json").write_text(
        json.dumps(
            {
                "status": "failed",
                "run_id": "directory-run",
                "checked_at": "2026-09-29T10:00:00+00:00",
                "safe_code": "DIRECTORY_SCHEMA_DRIFT",
            }
        )
    )
    (tmp_path / "rues-refresh-status.json").write_text("x" * (70 * 1024))
    index = SourceOperationsIndex(company_directory=SimpleNamespace(root=tmp_path))
    value = CapabilityRuntime.model_validate(index.capability("company_directory"))
    assert [(run.run_id, run.code) for run in value.runs] == [
        ("directory-run", "DIRECTORY_SCHEMA_DRIFT")
    ]
    gates = {gate.gate: gate for gate in value.gates}
    assert gates["schema"].state == "failed"
    assert gates["budget"].code == "PER_RUN_BOUNDS_ONLY"
    assert value.contracts == []  # the ontology is not configured in this process
