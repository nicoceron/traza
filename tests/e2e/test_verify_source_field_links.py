import hashlib
import json

import pytest
from releases.native_stack_r1.source_foundation_acceptance import rows, write_rows
from releases.native_stack_r1.verify_source_field_links import verify


def fixture(tmp_path):
    data, audit, component = (tmp_path / name for name in ("data", "audit", "component"))
    for path in (data, audit, component):
        path.mkdir()
    write_rows(
        data / "socrata-public-metadata-registry.jsonl.gz",
        [
            {
                "external_id": "abcd-1234",
                "source_metadata": {"literal": {"socrata_view": {"columns": [{"fieldName": "a"}]}}},
            }
        ],
    )
    legacy = hashlib.sha256(json.dumps("a").encode()).hexdigest()
    write_rows(
        audit / "normalized-datasets.jsonl.gz", [{"dataset_id": "abcd-1234", "batch_number": 1}]
    )
    write_rows(
        audit / "normalized-fields.jsonl.gz",
        [{"dataset_id": "abcd-1234", "source_field_key_sha256": legacy, "evidence_hash": "e" * 64}],
    )
    write_rows(
        component / "source-field-ledger.jsonl.gz",
        [
            {
                "dataset_id": "abcd-1234",
                "api_field_name": "a",
                "current_field_present": True,
                "source_field_key_sha256": hashlib.sha256(b"a").hexdigest(),
                "historical_evidence_available": True,
                "historical_source_field_key_sha256": legacy,
                "historical_field_evidence_sha256": "e" * 64,
            }
        ],
    )
    for path in (
        audit / "normalized-semantic-candidates.jsonl.gz",
        audit / "normalized-joins.jsonl.gz",
        component / "source-semantic-candidate-refs.jsonl.gz",
        component / "source-observed-join-refs.jsonl.gz",
    ):
        write_rows(path, [])
    return data, audit, component


def test_independent_verifier_witnesses_quoted_preimage(tmp_path):
    result = verify(*fixture(tmp_path))
    assert result["status"] == "pass"
    assert result["witnessed_encoding_counts"] == {"json_string": 1}


def test_independent_verifier_rejects_wrong_evidence(tmp_path):
    data, audit, component = fixture(tmp_path)
    path = component / "source-field-ledger.jsonl.gz"
    record = next(rows(path))
    record["historical_field_evidence_sha256"] = "f" * 64
    write_rows(path, [record])
    with pytest.raises(ValueError, match="EVIDENCE_HASH_MISMATCH"):
        verify(data, audit, component)
