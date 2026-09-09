import hashlib
import json

import pytest
from ops.runtime.ontology_coverage import OntologyCoverage
from releases.native_stack_r1.build_source_foundation import build, gap_components
from releases.native_stack_r1.source_foundation_acceptance import artifact_record, rows, write_rows

from cpdi_contracts import canonical_json_hash


def test_gap_assignment_rejects_escape_and_counts_pending(tmp_path):
    root = tmp_path / "gap-profiles"
    root.mkdir()
    identity = "www.datos.gov.co:aaaa-aaaa"
    assignment = {
        "parents": {identity: [{"source_field_key": "x"}]},
        "target_field_count": 1,
        "target_resource_count": 1,
        "batches": [{"component": "batch-0000", "dataset_ids": ["aaaa-aaaa"]}],
    }
    assignment["assignment_sha256"] = canonical_json_hash(assignment)
    (root / "assignment.json").write_text(json.dumps(assignment))
    components, summary = gap_components(tmp_path)
    assert components == []
    assert summary["pending_resource_count"] == 1
    assignment.pop("assignment_sha256")
    assignment["batches"][0]["component"] = "../../escape"
    assignment["assignment_sha256"] = canonical_json_hash(assignment)
    (root / "assignment.json").write_text(json.dumps(assignment))
    with pytest.raises(ValueError, match="PATH_INVALID"):
        gap_components(tmp_path)


def worker(output, component, records):
    root = output / component
    root.mkdir(parents=True)
    path = root / "resources.jsonl.gz"
    write_rows(path, records)
    (root / "manifest.json").write_text(
        json.dumps(
            {
                "version": "fixture/1",
                "resource_ledger_filename": path.name,
                "artifacts": {path.name: artifact_record(path)},
                "counts": {"records": len(records)},
                "raw_rows_retained": False,
                "semantic_auto_promoted": False,
            }
        )
    )


def fixture_inputs(tmp_path, *, omit_external=False):
    data, output = tmp_path / "data", tmp_path / "output"
    data.mkdir()
    socrata = {
        "external_id": "abcd-1234",
        "source_system_id": "source-socrata-materialized",
        "resource_kind": "dataset",
        "canonical_url": "https://www.datos.gov.co/d/abcd-1234",
        "source_metadata": {
            "literal": {
                "socrata_view": {
                    "columns": [
                        {"fieldName": "field_a"},
                        {"fieldName": "field_b"},
                    ]
                }
            }
        },
    }
    external = {
        "external_id": "entry",
        "source_system_id": "icde-geonetwork",
        "resource_kind": "metadata_record",
        "canonical_url": "https://example.gov.co/catalog",
    }
    write_rows(data / "socrata-public-metadata-registry.jsonl.gz", [socrata])
    write_rows(data / "external-metadata-registry.jsonl.gz", [external])
    (data / "ontology-mappings.json").write_text(
        json.dumps(
            {
                "mappings": [
                    {
                        "source_identity": "www.datos.gov.co:abcd-1234",
                        "mapping_id": "fixture-projection/1",
                    }
                ]
            }
        )
    )
    worker(
        output,
        "socrata",
        [
            {
                "source_identity": "www.datos.gov.co:abcd-1234",
                "catalog_record_sha256": canonical_json_hash(socrata),
                "structural_evidence_complete": True,
            }
        ],
    )
    field_file = output / "socrata" / "source-field-ledger.jsonl.gz"
    write_rows(
        field_file,
        [
            {
                "source_identity": "www.datos.gov.co:abcd-1234",
                "api_field_name": key,
                "source_field_key_sha256": hashlib.sha256(key.encode()).hexdigest(),
                "field_id": f"field:abcd-1234:{hashlib.sha256(key.encode()).hexdigest()}",
                "catalog_record_sha256": canonical_json_hash(socrata),
                "current_field_present": True,
                "historical_evidence_available": False,
            }
            for key in ("field_a", "field_b")
        ],
    )
    manifest_path = output / "socrata" / "manifest.json"
    field_manifest = json.loads(manifest_path.read_text())
    field_manifest["artifacts"][field_file.name] = artifact_record(field_file)
    manifest_path.write_text(json.dumps(field_manifest))
    worker(
        output,
        "geospatial",
        []
        if omit_external
        else [
            {
                "source_identity": "icde-geonetwork:entry",
                "catalog_record_sha256": canonical_json_hash(external),
            }
        ],
    )
    worker(
        output,
        "supplemental",
        [
            {
                "source_identity": "supplemental:extra",
                "source_family": "dane-other",
                "resource_kind": "metadata_record",
                "field_keys": [],
            }
        ],
    )
    worker(
        output,
        "live-socrata",
        [
            {
                "source_identity": "www.datos.gov.co:abcd-1234",
                "catalog_record_sha256": "f" * 64,
                "access_status": "verified_data",
                "structure_status": "fully_bound",
                "current_revision_verified": True,
                "response_identity_verified": True,
                "verified_evidence_sha256": ["f" * 64],
                "field_keys": ["field_a", "field_b"],
            }
        ],
    )
    supplemental = output / "supplemental"
    schema_file = supplemental / "supplemental-fields.jsonl.gz"
    write_rows(schema_file, [])
    schema_manifest = json.loads((supplemental / "manifest.json").read_text())
    schema_manifest["artifacts"][schema_file.name] = artifact_record(schema_file)
    (supplemental / "manifest.json").write_text(json.dumps(schema_manifest))
    return data, output


def test_combined_layer_preserves_all_sources_and_does_not_auto_approve(tmp_path):
    data, output = fixture_inputs(tmp_path)
    manifest = build(data, output, live_assignment_ids=["abcd-1234"])
    assert manifest["counts"]["known_resource_records"] == 3
    assert manifest["counts"]["current_inventory_records"] == 2
    assert manifest["counts"]["additional_evidence_resource_records"] == 1
    assert manifest["counts"]["exact_api_field_ownerships"] == 2
    assert manifest["counts"]["existing_scoped_dataset_projections"] == 1
    assert not manifest["counts"]["first_layer_complete"]
    actual = {r["source_identity"]: r for r in rows(output / "resources.jsonl.gz")}
    mapped = actual["www.datos.gov.co:abcd-1234"]
    assert mapped["current_revision_verified"]
    assert not mapped["whole_resource_usable"]
    assert mapped["source_revision_sha256"] == "f" * 64
    assert len(mapped["evidence_refs"]) == 2
    assert build(data, output, live_assignment_ids=["abcd-1234"]) == manifest
    summary = OntologyCoverage._foundation_summary(output)
    assert summary["available"] and summary["known_resource_records"] == 3
    assert not summary["first_layer_complete"]


def test_missing_external_or_live_assignment_rejects_build(tmp_path):
    data, output = fixture_inputs(tmp_path, omit_external=True)
    with pytest.raises(ValueError, match="COVERAGE_FAILED"):
        build(data, output, live_assignment_ids=["abcd-1234"])
    assert not (output / "manifest.json").exists()


def test_missing_live_result_cannot_be_hidden_as_success(tmp_path):
    data, output = fixture_inputs(tmp_path)
    with pytest.raises(ValueError, match="COVERAGE_FAILED"):
        build(data, output, live_assignment_ids=["abcd-1234", "efgh-5678"])


def test_build_requires_specialized_gap_verification(tmp_path, monkeypatch):
    from releases.native_stack_r1 import (
        build_source_foundation as builder,
        verify_source_gap_profiles as verifier,
    )

    data, output = fixture_inputs(tmp_path)
    worker(output, "gap-profiles/batch-0000", [])
    monkeypatch.setattr(builder, "gap_components", lambda output: (["gap-profiles/batch-0000"], {}))

    def reject(root, output=None):
        raise ValueError("GAP_FIELD_PRESENCE_COUNTER_INVALID")

    monkeypatch.setattr(verifier, "verify", reject)
    with pytest.raises(ValueError, match="GAP_FIELD_PRESENCE_COUNTER_INVALID"):
        build(data, output, live_assignment_ids=["abcd-1234"])


def test_schema_drift_blocks_reuse_even_when_live_worker_says_complete(tmp_path):
    data, output = fixture_inputs(tmp_path)
    path = data / "socrata-public-metadata-registry.jsonl.gz"
    record = next(rows(path))
    record["source_metadata"]["literal"]["socrata_view"]["columns"].append({"fieldName": "new"})
    write_rows(path, [record])
    with pytest.raises(ValueError, match="CATALOG_HASH_MISMATCH"):
        build(data, output, live_assignment_ids=["abcd-1234"])
    # Refresh the offline binder's catalog pin, leaving the older live schema
    # untouched: the combined layer must still reject its revision claim.
    root = output / "socrata"
    path = root / "resources.jsonl.gz"
    bound = next(rows(path)) | {"catalog_record_sha256": canonical_json_hash(record)}
    write_rows(path, [bound])
    manifest = json.loads((root / "manifest.json").read_text())
    manifest["artifacts"][path.name] = artifact_record(path)
    field_path = root / "source-field-ledger.jsonl.gz"
    field_records = list(rows(field_path))
    field_records.append(
        field_records[0]
        | {
            "api_field_name": "new",
            "source_field_key_sha256": hashlib.sha256(b"new").hexdigest(),
            "field_id": f"field:abcd-1234:{hashlib.sha256(b'new').hexdigest()}",
        }
    )
    for field in field_records:
        field["catalog_record_sha256"] = canonical_json_hash(record)
    write_rows(field_path, field_records)
    manifest["artifacts"][field_path.name] = artifact_record(field_path)
    (root / "manifest.json").write_text(json.dumps(manifest))
    build(data, output, live_assignment_ids=["abcd-1234"])
    actual = next(
        r
        for r in rows(output / "resources.jsonl.gz")
        if r["source_identity"] == "www.datos.gov.co:abcd-1234"
    )
    assert not actual["current_revision_verified"]
    assert not actual["live_schema_matches_catalog"]
    drift = list(rows(output / "live-schema-drift.jsonl.gz"))
    assert len(drift) == 1
    assert drift[0]["catalog_fields_not_in_live_schema"] == ["new"]
    assert drift[0]["new_live_field_keys"] == []
    assert drift[0]["review_required"] and not drift[0]["auto_usable"]


def test_new_live_field_is_preserved_without_rewriting_catalog(tmp_path):
    data, output = fixture_inputs(tmp_path)
    directory = output / "live-socrata"
    path = directory / "resources.jsonl.gz"
    record = next(rows(path))
    record["field_keys"].append("live_new")
    write_rows(path, [record])
    manifest_path = directory / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["artifacts"][path.name] = artifact_record(path)
    manifest_path.write_text(json.dumps(manifest))
    result = build(data, output, live_assignment_ids=["abcd-1234"])
    drift = next(rows(output / "live-schema-drift.jsonl.gz"))
    assert drift["new_live_field_keys"] == ["live_new"]
    assert result["counts"]["new_live_field_declarations"] == 1
    assert result["counts"]["exact_api_field_ownerships"] == 2
    resource = next(
        r
        for r in rows(output / "resources.jsonl.gz")
        if r["source_identity"] == record["source_identity"]
    )
    assert "live_new" in resource["live_field_keys"]
    assert "live_new" not in resource["field_keys"]
    assert not resource["whole_resource_usable"]


def test_review_directory_cannot_escape_foundation(tmp_path):
    data, output = fixture_inputs(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (output / "semantic-reviews").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="REVIEW_DIRECTORY_ESCAPE"):
        build(data, output, live_assignment_ids=["abcd-1234"])


def test_runtime_rejects_false_completion_flag(tmp_path):
    from cpdi_contracts import ContractViolation

    data, output = fixture_inputs(tmp_path)
    build(data, output, live_assignment_ids=["abcd-1234"])
    path = output / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["counts"]["first_layer_complete"] = True
    path.write_text(json.dumps(manifest))
    with pytest.raises(ContractViolation, match="failed verification"):
        OntologyCoverage._foundation_summary(output)


def test_verified_enrichments_are_exposed_without_semantic_promotion(tmp_path):
    from cpdi_contracts import ContractViolation

    data, output = fixture_inputs(tmp_path)
    worker(output, "siep-mapping", [])
    manifest = build(data, output, live_assignment_ids=["abcd-1234"])
    item = manifest["counts"]["source_evidence_enrichments"]["siep-mapping"]
    assert item["semantic_auto_promoted"] is False
    assert item["counts"] == {"records": 0}
    summary = OntologyCoverage._foundation_summary(output)
    assert summary["source_evidence_enrichments"]["siep-mapping"] == item
    assert summary["first_layer_complete"] is False
    path = output / "siep-mapping" / "manifest.json"
    path.write_text(path.read_text() + " ")
    with pytest.raises(ContractViolation, match="failed verification"):
        OntologyCoverage._foundation_summary(output)


def test_live_recovery_flows_into_resource_counts_and_field_evidence(tmp_path):
    import asyncio

    import httpx
    from releases.native_stack_r1.source_foundation_gap_profiles import GapProfileRunner, prepare
    from releases.native_stack_r1.source_foundation_live import _WallClock, socrata_host_policy

    from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient

    data, output = fixture_inputs(tmp_path)
    build(data, output, live_assignment_ids=["abcd-1234"])
    prepare(output, output / "gap-profiles")

    def handler(request):
        if "/api/views/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "id": "abcd-1234",
                    "rowsUpdatedAt": 1,
                    "columns": [
                        {"fieldName": key, "dataTypeName": "text"} for key in ("field_a", "field_b")
                    ],
                },
            )
        select = request.url.params.get("$select", "")
        if "as total" in select:
            return httpx.Response(200, json=[{"total": "1", "f0": "0"}])
        if "count(*)" in select:
            return httpx.Response(200, json=[{"count": "1"}])
        return httpx.Response(200, json=[{"field_a": "PRIVATE"}])

    async def scenario():
        raw = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client = ManagedHttpClient(
            HostPolicyRegistry([socrata_host_policy()]),
            output / ".scratch",
            client=raw,
            resolver=lambda host: asyncio.sleep(0, result=["8.8.8.8"]),
            clock=_WallClock(),
        )
        try:
            await GapProfileRunner(
                client=client,
                output_dir=output / "gap-profiles/batch-0000",
                historical_receipt=None,
                dataset_ids=["abcd-1234"],
                target_fields={"abcd-1234": ["field_a", "field_b"]},
            ).run_async()
        finally:
            await client.close()
            await raw.aclose()

    asyncio.run(scenario())
    result = build(data, output, live_assignment_ids=["abcd-1234"])
    fields = {row["source_field_key"]: row for row in rows(output / "field-ownership.jsonl.gz")}
    assert fields["field_a"]["evidence_kind"] == "live_bounded_field_profile"
    assert fields["field_b"]["evidence_kind"] == "source_native_zero_non_null_count"
    resource = next(
        row
        for row in rows(output / "resources.jsonl.gz")
        if row["source_identity"] == "www.datos.gov.co:abcd-1234"
    )
    assert resource["response_identity_verified"] is True
    assert resource["row_count_observation"]["row_count"] == 1
    assert resource["row_count_observation"]["observed_at"]
    assert resource["row_count_observation"]["source_native_receipt_verified"] is True
    assert resource["source_revision_observed_at"]
    assert not resource["whole_resource_usable"]
    assert result["counts"]["missing_field_recovery"]["field_statuses"] == {
        "non_null_values_profiled": 1,
        "source_native_zero_non_null_count": 1,
    }
    assert "PRIVATE" not in json.dumps(resource)
