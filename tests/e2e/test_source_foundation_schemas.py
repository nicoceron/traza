import json

import pytest
from releases.native_stack_r1.source_foundation_acceptance import artifact_record, rows, write_rows
from releases.native_stack_r1.source_foundation_schemas import build_schemas


def fixture(tmp_path, records):
    component, output = tmp_path / "component", tmp_path / "output"
    component.mkdir()
    output.mkdir()
    path = component / "supplemental-fields.jsonl.gz"
    write_rows(path, records)
    return output, component, {"artifacts": {path.name: artifact_record(path)}}


def binding(identity, binding_id, sheet=0):
    return {
        "source_identity": identity,
        "field_binding_id": binding_id,
        "binding_kind": "sheet_schema",
        "fields": [
            {
                "source_field_key": "amount",
                "position": 0,
                "observed_sample_profile": {"rows_considered": 3},
            }
        ],
        "source_binding": {"sheet_position": sheet},
        "schema_status": "metadata_declared_and_sample_profiled",
        "sample_rows_considered": 3,
        "source_family": "fixture",
    }


def test_equal_schema_shared_storage_does_not_merge_resources_or_sheets(tmp_path):
    records = [binding("a", "1"), binding("a", "2", 1), binding("b", "3")]
    output, component, manifest = fixture(tmp_path, records)
    result = build_schemas(output, component, manifest, {"a", "b"})
    assert result["counts"]["distinct_schema_definitions"] == 1
    assert result["counts"]["schema_binding_receipts"] == 3
    schemas = list(rows(output / "source-schemas.jsonl.gz"))
    assert "observed_sample_profile" not in json.dumps(schemas)
    bindings = list(rows(output / "resource-schema-bindings.jsonl.gz"))
    assert [r["source_binding"]["sheet_position"] for r in bindings] == [0, 1, 0]
    assert all(r["auto_usable"] is False for r in bindings)
    assert not list(output.glob("schema-index-*"))


def test_blank_source_header_is_preserved_by_position_not_invented(tmp_path):
    record = binding("a", "1")
    record["fields"][0]["source_field_key"] = ""
    output, component, manifest = fixture(tmp_path, [record])
    result = build_schemas(output, component, manifest, {"a"})
    schema = next(rows(output / "source-schemas.jsonl.gz"))
    assert schema["fields"][0]["source_field_key"] == ""
    assert schema["fields"][0]["position"] == 0
    assert result["counts"]["anonymous_field_declaration_occurrences"] == 1


@pytest.mark.parametrize("mode", ["missing_owner", "duplicate_binding"])
def test_schema_integrity_fails_closed(tmp_path, mode):
    records = [binding("a", "1")]
    if mode == "duplicate_binding":
        records *= 2
    output, component, manifest = fixture(tmp_path, records)
    with pytest.raises(ValueError, match="FOUNDATION_"):
        build_schemas(output, component, manifest, set() if mode == "missing_owner" else {"a"})
    assert not list(output.glob("schema-index-*"))
