import json

import pytest
from releases.native_stack_r1.source_foundation_acceptance import artifact_record, write_rows
from releases.native_stack_r1.source_foundation_verify import (
    validate_retention_shape,
    verify_component,
)


def bundle(tmp_path, records):
    path = tmp_path / "resources.jsonl.gz"
    write_rows(path, records)
    manifest = {
        "version": "synthetic/1",
        "raw_rows_retained": False,
        "semantic_auto_promoted": False,
        "artifacts": {path.name: artifact_record(path)},
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    return manifest


def test_actual_ledger_bytes_and_counts_not_worker_success_label(tmp_path):
    bundle(tmp_path, [{"source_identity": "fixture", "auto_usable": False}])
    result = verify_component(tmp_path)
    assert result["status"] == "pass"
    assert result["independent_record_counts"] == {"resources.jsonl.gz": 1}
    assert not result["semantic_approval"]


@pytest.mark.parametrize(
    "value",
    [
        {"nested": {"raw_rows": [{"value": "synthetic-private"}]}},
        {"candidate": {"auto_usable": True}},
        {"raw_rows_retained": None},
        {"raw_pii_retained": True},
    ],
)
def test_forbidden_retention_flags_cannot_hide_in_nested_record(value):
    with pytest.raises(ValueError, match="FOUNDATION_"):
        validate_retention_shape(value)


def test_manifest_and_worker_flags_both_checked(tmp_path):
    manifest = bundle(tmp_path, [{"source_identity": "fixture", "auto_merge": True}])
    with pytest.raises(ValueError, match="UNSAFE_FLAG"):
        verify_component(tmp_path)
    manifest["semantic_auto_promoted"] = True
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="MANIFEST_INVALID"):
        verify_component(tmp_path)
