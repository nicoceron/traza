import pytest
from releases.native_stack_r1.source_foundation_acceptance import rows, write_rows
from releases.native_stack_r1.source_foundation_graph import build_graph
from releases.native_stack_r1.verify_source_graph import verify

from cpdi_contracts import canonical_json_hash


def fixture(tmp_path):
    resources = [{"source_identity": "a", "catalog_record_sha256": "a" * 64}]
    definition = {"fields": [{"source_field_key": "x"}], "binding_kind": "test"}
    schema = {**definition, "schema_sha256": canonical_json_hash(definition)}
    binding = {
        "source_identity": "a",
        "schema_binding_id": "binding-a",
        "schema_sha256": schema["schema_sha256"],
        "field_declaration_count": 1,
        "binding_evidence_sha256": "b" * 64,
        "auto_usable": False,
        "equal_schema_is_equal_data": False,
    }
    write_rows(tmp_path / "resources.jsonl.gz", resources)
    write_rows(tmp_path / "source-schemas.jsonl.gz", [schema])
    write_rows(tmp_path / "resource-schema-bindings.jsonl.gz", [binding])
    build_graph(tmp_path, resources, [], schema_bindings=[binding])


def test_independent_graph_verifier_accepts_referentially_sound_graph(tmp_path):
    fixture(tmp_path)
    result = verify(tmp_path)
    assert result["status"] == "pass"
    assert result["counts"]["schema_bindings_verified"] == 1
    assert result["semantic_approval"] is False


def test_independent_graph_verifier_rejects_missing_nodes(tmp_path):
    fixture(tmp_path)
    path = tmp_path / "source-provenance-graph.jsonl.gz"
    records = list(rows(path))
    records = records[1:]
    write_rows(path, records)
    with pytest.raises(ValueError, match="DANGLING_ENDPOINT"):
        verify(tmp_path)
