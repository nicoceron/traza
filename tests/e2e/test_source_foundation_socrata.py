from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path

import pytest
import releases.native_stack_r1.source_foundation_socrata as socrata_module
from releases.native_stack_r1.source_foundation_socrata import (
    AUDIT_ARTIFACTS,
    build,
    field_id,
    field_key_sha256,
    legacy_json_string_field_key_sha256,
)
from releases.native_stack_r1.source_foundation_verify import verify_component

from cpdi_contracts import canonical_json_dumps


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_gzip_rows(path: Path, rows: list[dict]) -> None:
    with (
        path.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed,
    ):
        for row in rows:
            compressed.write((canonical_json_dumps(row) + "\n").encode("utf-8"))


def _current_record(dataset_id: str, columns: list[dict]) -> dict:
    return {
        "external_id": dataset_id,
        "source_system_id": "source-socrata-materialized",
        "resource_kind": "dataset",
        "fingerprint_sha256": "a" * 64,
        "source_metadata": {
            "exact_count": 12,
            "metadata_response_sha256": "b" * 64,
            "count_response_sha256": "c" * 64,
            "literal": {"socrata_view": {"columns": columns}},
        },
    }


def _column(field_name: str, data_type: str, label: str) -> dict:
    return {
        "fieldName": field_name,
        "dataTypeName": data_type,
        "name": label,
        "description": "untrusted description",
    }


def _audit_field(
    dataset_id: str,
    field_name: str,
    *,
    declared_type: str = "text",
    observed_type: str = "text",
) -> dict:
    key_hash = field_key_sha256(field_name)
    return {
        "dataset_id": dataset_id,
        "field_id": field_id(dataset_id, key_hash),
        "source_field_key_sha256": key_hash,
        "field_ordinal": 0,
        "declared_type_untrusted": declared_type,
        "observed_type": observed_type,
        "observed_type_counts": {observed_type: 4},
        "non_null_values": 4,
        "distinct_values": 3,
        "null_fraction": 0.0,
        "evidence_hash": "d" * 64,
    }


def _audit_field_with_hash(
    dataset_id: str,
    field_name: str,
    key_hash: str,
    *,
    declared_type: str = "text",
    observed_type: str = "text",
) -> dict:
    record = _audit_field(
        dataset_id,
        field_name,
        declared_type=declared_type,
        observed_type=observed_type,
    )
    record["source_field_key_sha256"] = key_hash
    record["field_id"] = field_id(dataset_id, key_hash)
    return record


def _make_fixture(
    tmp_path: Path,
    *,
    columns: list[dict] | None = None,
    old_fields: list[dict] | None = None,
    candidates: list[dict] | None = None,
    joins: list[dict] | None = None,
    dataset_id: str = "abcd-1234",
) -> tuple[Path, Path, Path]:
    data = tmp_path / "current.jsonl.gz"
    audit = tmp_path / "audit"
    output = tmp_path / "output"
    audit.mkdir(parents=True)
    data.parent.mkdir(parents=True, exist_ok=True)
    columns = columns or [
        _column("codigo", "text", "misleading amount label"),
        _column("amount", "number", "misleading identifier label"),
    ]
    _write_gzip_rows(data, [_current_record(dataset_id, columns)])

    old_dataset = {
        "dataset_id": dataset_id,
        "evidence_status": "complete",
        "sample_rows_observed": 4,
        "observed_field_count": len(old_fields or []),
        "source_record_sha256": "e" * 64,
    }
    rows_by_name = {
        "datasets": [old_dataset],
        "fields": old_fields or [],
        "candidates": candidates or [],
        "joins": joins or [],
    }
    merged_outputs = {}
    for logical_name, filename in AUDIT_ARTIFACTS.items():
        path = audit / filename
        _write_gzip_rows(path, rows_by_name[logical_name])
        merged_outputs[logical_name] = {
            "path": filename,
            "count": len(rows_by_name[logical_name]),
            "sha256": _sha256(path),
        }
    manifest = {"merged_outputs": merged_outputs}
    (audit / "manifest.json").write_text(
        json.dumps(manifest, sort_keys=True) + "\n", encoding="utf-8"
    )
    (audit / "NORMALIZATION_REPORT.md").write_text(
        "metadata-only review receipt\n", encoding="utf-8"
    )
    (audit / "validation-report.json").write_text(
        json.dumps({"valid": True, "raw_values_retained": False}) + "\n",
        encoding="utf-8",
    )
    return data, audit, output


def _read_rows(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def test_exact_field_hash_binding_and_contract_shape(tmp_path: Path) -> None:
    dataset_id = "abcd-1234"
    matching = _audit_field(dataset_id, "codigo")
    orphan = _audit_field(dataset_id, "legacy_field")
    candidate = {
        "candidate_id": "candidate:" + "1" * 64,
        "dataset_id": dataset_id,
        "field_id": matching["field_id"],
        "candidate_type": "identifier_candidate",
        "canonical_value": "semantic-tag-only",
        "confidence": 0.7,
        "evidence_count": 4,
        "evidence_hash": "f" * 64,
        "trust_class": "historical",
    }
    join = {
        "join_id": "join:" + "2" * 64,
        "left_dataset_id": dataset_id,
        "left_field_id": matching["field_id"],
        "right_reference": "review_reference",
        "join_kind": "review_only",
        "tested_count": 4,
        "matched_count": 2,
        "observed_match_ratio": 0.5,
        "confidence": 0.4,
        "evidence_hash": "1" * 64,
    }
    data, audit, output = _make_fixture(
        tmp_path,
        old_fields=[matching, orphan],
        candidates=[candidate],
        joins=[join],
    )

    manifest = build(data, audit, output)
    assert manifest["version"] == "source-foundation-socrata/1.0.0"
    assert manifest["input_sha256"] == _sha256(data)
    assert manifest["resource_ledger_filename"] == "source-resource-ledger.jsonl.gz"
    assert manifest["source_identity_key"] == "source_identity"
    assert manifest["raw_rows_retained"] is False
    assert manifest["semantic_auto_promoted"] is False
    assert set(manifest["artifacts"]) == {
        "source-resource-ledger.jsonl.gz",
        "source-historical-orphan-resource-ledger.jsonl.gz",
        "source-field-ledger.jsonl.gz",
        "source-semantic-candidate-refs.jsonl.gz",
        "source-observed-join-refs.jsonl.gz",
        "source-reconciliation-issues.jsonl.gz",
    }
    assert all(
        set(declaration) == {"sha256", "records"} for declaration in manifest["artifacts"].values()
    )

    resources = _read_rows(output / "source-resource-ledger.jsonl.gz")
    historical_orphan_resources = _read_rows(
        output / "source-historical-orphan-resource-ledger.jsonl.gz"
    )
    fields = _read_rows(output / "source-field-ledger.jsonl.gz")
    assert len(resources) == 1
    assert historical_orphan_resources == []
    assert resources[0]["current_inventory_present"] is True
    assert resources[0]["current_declared_field_count"] == 2
    assert resources[0]["matched_historical_field_count"] == 1
    assert resources[0]["structural_evidence_complete"] is False
    current = next(row for row in fields if row["current_field_present"])
    assert current["api_field_name"] == "codigo"
    assert current["source_field_key_sha256"] == field_key_sha256("codigo")
    assert current["historical_evidence_available"] is True
    assert current["semantic_approval_status"] == "not_approved"
    orphan_row = next(row for row in fields if row["orphan_evidence"])
    assert orphan_row["api_field_name"] is None
    assert orphan_row["historical_evidence_available"] is True
    assert (
        "canonical_value" not in _read_rows(output / "source-semantic-candidate-refs.jsonl.gz")[0]
    )
    assert verify_component(output)["status"] == "pass"


def test_dataset_scoped_candidate_is_not_a_broken_field_reference(tmp_path):
    candidate = {
        "candidate_id": "candidate:" + "1" * 64,
        "dataset_id": "abcd-1234",
        "field_id": "",
        "candidate_type": "domain",
        "evidence_hash": "f" * 64,
        "trust_class": "source_claim_untrusted",
    }
    data, audit, output = _make_fixture(tmp_path, candidates=[candidate])
    manifest = build(data, audit, output)
    result = _read_rows(output / "source-semantic-candidate-refs.jsonl.gz")[0]
    assert result["candidate_scope"] == "dataset"
    assert result["historical_evidence_available"]
    assert result["field_id"] is None and not result["current_field_present"]
    assert not result["orphan_evidence"]
    assert result["auto_usable"] is False
    assert manifest["counts"]["semantic_candidates_dataset_scoped"] == 1
    assert manifest["counts"]["semantic_candidates_orphan"] == 0
    assert not any(
        r["issue_type"] == "orphan_semantic_candidate_reference"
        for r in _read_rows(output / "source-reconciliation-issues.jsonl.gz")
    )


def test_hash_mismatch_is_missing_and_orphan_evidence(tmp_path: Path) -> None:
    dataset_id = "abcd-1234"
    wrong = _audit_field(dataset_id, "not_codigo")
    data, audit, output = _make_fixture(tmp_path, old_fields=[wrong])
    manifest = build(data, audit, output)
    assert manifest["counts"]["current_fields_matched_historical"] == 0
    assert manifest["counts"]["current_fields_missing_historical"] == 2
    assert manifest["counts"]["orphan_historical_fields"] == 1
    fields = _read_rows(output / "source-field-ledger.jsonl.gz")
    current = [row for row in fields if row["current_field_present"]]
    assert all(row["historical_evidence_available"] is False for row in current)
    assert sum(row["orphan_evidence"] for row in fields) == 1


def test_json_string_legacy_hash_binds_and_remaps_refs(tmp_path: Path) -> None:
    dataset_id = "abcd-1234"
    historical_hash = legacy_json_string_field_key_sha256("codigo")
    old = _audit_field_with_hash(dataset_id, "codigo", historical_hash)
    candidate = {
        "candidate_id": "candidate:" + "7" * 64,
        "dataset_id": dataset_id,
        "field_id": old["field_id"],
        "candidate_type": "identifier_candidate",
        "confidence": 0.8,
        "evidence_count": 2,
        "evidence_hash": "8" * 64,
    }
    join = {
        "join_id": "join:" + "9" * 64,
        "left_dataset_id": dataset_id,
        "left_field_id": old["field_id"],
        "right_reference": "review_reference",
        "join_kind": "review_only",
        "tested_count": 2,
        "matched_count": 1,
        "observed_match_ratio": 0.5,
        "confidence": 0.4,
        "evidence_hash": "a" * 64,
    }
    data, audit, output = _make_fixture(
        tmp_path, old_fields=[old], candidates=[candidate], joins=[join]
    )

    manifest = build(data, audit, output)
    assert manifest["counts"]["historical_fields_bound_json_string"] == 1
    assert manifest["counts"]["historical_fields_bound_total"] == 1
    assert manifest["counts"]["current_fields_matched_historical"] == 1
    assert manifest["counts"]["orphan_historical_fields"] == 0

    fields = _read_rows(output / "source-field-ledger.jsonl.gz")
    current = next(row for row in fields if row["current_field_present"])
    assert current["source_field_key_sha256"] == field_key_sha256("codigo")
    assert current["historical_source_field_key_sha256"] == historical_hash
    assert current["historical_field_id"] == old["field_id"]
    assert current["binding_method"] == "legacy_json_string_field_name"

    candidates = _read_rows(output / "source-semantic-candidate-refs.jsonl.gz")
    joins = _read_rows(output / "source-observed-join-refs.jsonl.gz")
    assert candidates[0]["source_field_key_sha256"] == field_key_sha256("codigo")
    assert candidates[0]["historical_source_field_key_sha256"] == historical_hash
    assert candidates[0]["binding_method"] == "legacy_json_string_field_name"
    assert candidates[0]["orphan_evidence"] is False
    assert joins[0]["left_field_key_sha256"] == field_key_sha256("codigo")
    assert joins[0]["historical_source_field_key_sha256"] == historical_hash
    assert joins[0]["binding_method"] == "legacy_json_string_field_name"
    assert joins[0]["orphan_evidence"] is False


def test_ambiguous_legacy_hash_is_review_only_and_unbound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset_id = "abcd-1234"
    ambiguous_hash = "f" * 64
    monkeypatch.setattr(
        socrata_module,
        "legacy_json_string_field_key_sha256",
        lambda field_name: ambiguous_hash,
    )
    old = _audit_field_with_hash(dataset_id, "historic", ambiguous_hash)
    data, audit, output = _make_fixture(tmp_path, old_fields=[old])

    manifest = build(data, audit, output)
    assert manifest["counts"]["historical_fields_ambiguous"] == 1
    assert manifest["counts"]["historical_fields_bound_total"] == 0
    assert manifest["counts"]["orphan_historical_fields"] == 1
    orphan = next(
        row for row in _read_rows(output / "source-field-ledger.jsonl.gz") if row["orphan_evidence"]
    )
    assert orphan["binding_method"] == "ambiguous_exact_hash_multiple_api_keys"
    assert orphan["historical_source_field_key_sha256"] == ambiguous_hash
    issues = _read_rows(output / "source-reconciliation-issues.jsonl.gz")
    assert any(issue["issue_type"] == "ambiguous_exact_historical_hash_binding" for issue in issues)


def test_old_manifest_hash_mismatch_fails_closed(tmp_path: Path) -> None:
    data, audit, output = _make_fixture(tmp_path, old_fields=[_audit_field("abcd-1234", "codigo")])
    manifest_path = audit / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["merged_outputs"]["fields"]["sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="AUDIT_ARTIFACT_HASH_MISMATCH"):
        build(data, audit, output)


def test_duplicate_current_resource_and_field_identities_fail_closed(
    tmp_path: Path,
) -> None:
    _data, audit, output = _make_fixture(tmp_path, old_fields=[])
    duplicate_data = tmp_path / "duplicate.jsonl.gz"
    record = _current_record("abcd-1234", [_column("codigo", "text", "label")])
    _write_gzip_rows(duplicate_data, [record, record])
    with pytest.raises(ValueError, match="CURRENT_DUPLICATE_RESOURCE_IDENTITY"):
        build(duplicate_data, audit, output)

    duplicate_field_data, duplicate_field_audit, duplicate_output = _make_fixture(
        tmp_path / "fields", old_fields=[]
    )
    duplicate_field_data = tmp_path / "fields-current.jsonl.gz"
    _write_gzip_rows(
        duplicate_field_data,
        [
            _current_record(
                "abcd-1234",
                [_column("codigo", "text", "first"), _column("codigo", "number", "second")],
            )
        ],
    )
    with pytest.raises(ValueError, match="CURRENT_DUPLICATE_FIELD_IDENTITY"):
        build(duplicate_field_data, duplicate_field_audit, duplicate_output)


def test_schema_drift_and_semantics_stay_review_only(tmp_path: Path) -> None:
    dataset_id = "abcd-1234"
    old = _audit_field(dataset_id, "codigo", declared_type="number", observed_type="number")
    old_extra = _audit_field(dataset_id, "removed_field")
    candidate = {
        "candidate_id": "candidate:" + "3" * 64,
        "dataset_id": dataset_id,
        "field_id": old["field_id"],
        "candidate_type": "measure_candidate",
        "canonical_value": "measure-tag",
        "confidence": "medium",
        "evidence_count": 1,
        "evidence_hash": "4" * 64,
        "trust_class": "unreviewed",
    }
    join = {
        "join_id": "join:" + "5" * 64,
        "left_dataset_id": dataset_id,
        "left_field_id": old["field_id"],
        "right_reference": "review_reference",
        "join_kind": "proposed",
        "tested_count": 1,
        "matched_count": 1,
        "observed_match_ratio": 1.0,
        "confidence": "low",
        "evidence_hash": "6" * 64,
    }
    data, audit, output = _make_fixture(
        tmp_path,
        old_fields=[old, old_extra],
        candidates=[candidate],
        joins=[join],
    )
    manifest = build(data, audit, output)
    resource = _read_rows(output / "source-resource-ledger.jsonl.gz")[0]
    assert resource["schema_revision_uncertain"] is True
    assert (
        resource["schema_revision_status"]
        == "field_key_evidence_set_differs_schema_revision_unknown"
    )
    assert resource["field_key_evidence_difference_field_count"] == 2
    assert resource["schema_revision_change_proven"] is False
    assert resource["declared_type_label_difference_field_count"] == 1
    assert resource["type_label_differences_not_incompatibilities"] is True
    assert resource["structural_evidence_complete"] is False
    assert manifest["counts"]["semantic_approved_resources"] == 0
    assert manifest["semantic_auto_promoted"] is False

    candidates = _read_rows(output / "source-semantic-candidate-refs.jsonl.gz")
    joins = _read_rows(output / "source-observed-join-refs.jsonl.gz")
    assert all(row["review_required"] is True for row in candidates + joins)
    assert all(row["auto_usable"] is False for row in candidates + joins)
    assert all(row["semantic_auto_promoted"] is False for row in candidates + joins)
    assert all(row["orphan_evidence"] is False for row in candidates + joins)
    issues = _read_rows(output / "source-reconciliation-issues.jsonl.gz")
    type_label_issues = [
        issue for issue in issues if "type_label_difference" in issue["issue_type"]
    ]
    assert type_label_issues
    assert all(issue["blocking"] is False for issue in type_label_issues)
    assert all(
        issue["details"]["type_label_differences_not_incompatibilities"] is True
        for issue in type_label_issues
    )
