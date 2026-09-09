import json
from pathlib import Path

import pytest
from releases.native_stack_r1.source_foundation_acceptance import (
    SEMANTIC_ASPECTS,
    digest,
    evidence_row_hash,
    write_rows,
)
from releases.native_stack_r1.source_foundation_review_registry import (
    FRESHNESS_PINNED_REVISION,
    REGISTRY_CONTRACT_VERSION,
    REVIEW_CONTRACT_VERSION,
    TEST_RECEIPT_CONTRACT_VERSION,
    ReviewRegistryError,
    acceptance_summary_with_reviews,
    load_reviews,
    readiness_with_reviews,
)

from cpdi_contracts import canonical_json_hash

OBSERVED_AT = "2026-01-01T12:00:00+00:00"
AS_OF = "2026-01-02T00:00:00+00:00"
RECHECK_BY = "2026-01-02T11:59:59+00:00"


def _resource() -> dict:
    return {
        "source_identity": "source:dataset",
        "catalog_record_sha256": "a" * 64,
        "source_revision_sha256": "c" * 64,
        "source_revision_observed_at": OBSERVED_AT,
        "revision_verification_scope": "at_recorded_observation_time_only",
        "response_identity_verified": True,
        "field_keys": ["a", "b"],
        "verified_evidence_sha256": [],
        "access_status": "verified_data",
        "structure_status": "fully_bound",
        "current_revision_verified": True,
    }


def _write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n")


def _fixture(
    tmp_path: Path,
    *,
    review_revision: str | None = None,
    receipt_status: str = "passed",
    test_status: str = "passed",
) -> tuple[dict, dict, str, str]:
    resource = _resource()
    evidence_record = {
        "source_identity": resource["source_identity"],
        "catalog_record_sha256": resource["catalog_record_sha256"],
        "source_revision_sha256": resource["source_revision_sha256"],
        "source_revision_observed_at": OBSERVED_AT,
        "revision_verified_as_of": OBSERVED_AT,
        "evidence_kind": "bounded-source-documentation",
        "source_ref": "source-revision-documentation",
        "raw_values_retained": False,
    }
    evidence_hash = evidence_row_hash(evidence_record)
    evidence_path = tmp_path / "evidence.jsonl.gz"
    write_rows(evidence_path, [evidence_record])

    receipt = {
        "contract_version": TEST_RECEIPT_CONTRACT_VERSION,
        "artifact_id": "review-source-dataset",
        "source_identity": resource["source_identity"],
        "catalog_record_sha256": resource["catalog_record_sha256"],
        "source_revision_sha256": resource["source_revision_sha256"],
        "source_revision_observed_at": OBSERVED_AT,
        "revision_verified_as_of": OBSERVED_AT,
        "field_keys": ["a", "b"],
        "field_set_sha256": canonical_json_hash(["a", "b"]),
        "status": receipt_status,
        "evidence_sha256": [evidence_hash],
        "tests": [
            {
                "name": "whole-resource-mapping",
                "status": test_status,
                "passed": test_status == "passed",
                "evidence_sha256": [evidence_hash],
            }
        ],
        "raw_values_retained": False,
    }
    receipt_path = tmp_path / "mapping-tests.json"
    _write_json(receipt_path, receipt)
    receipt_hash = digest(receipt_path)

    revision = review_revision or resource["source_revision_sha256"]
    review = {
        "source_identity": resource["source_identity"],
        "catalog_record_sha256": resource["catalog_record_sha256"],
        "source_revision_sha256": revision,
        "reviewer": "steward:fixture",
        "scope": "whole_resource",
        "status": "reviewed",
        "auto_create_canonical_entities": False,
        "field_dispositions": [
            {
                "source_field_key": key,
                "disposition": "mapped",
                "rule": "fixture explicit rule",
                "target_concept": "FixtureObservation",
                "evidence_sha256": [evidence_hash],
            }
            for key in ("a", "b")
        ],
        "aspects": {
            name: {
                "status": "resolved",
                "rule": "fixture explicit rule",
                "evidence_sha256": [evidence_hash],
            }
            for name in SEMANTIC_ASPECTS
        },
        "test_receipt_sha256": [receipt_hash],
        "source_observation": {
            "source_revision_observed_at": OBSERVED_AT,
            "revision_verified_as_of": OBSERVED_AT,
            "source_revision_sha256": resource["source_revision_sha256"],
            "field_set_sha256": canonical_json_hash(["a", "b"]),
            "recheck_by": RECHECK_BY,
            "runtime_recheck_required": True,
        },
    }
    artifact = {
        "contract_version": REVIEW_CONTRACT_VERSION,
        "artifact_id": "review-source-dataset",
        "resource_pin": {
            "source_identity": resource["source_identity"],
            "catalog_record_sha256": resource["catalog_record_sha256"],
            "source_revision_sha256": revision,
            "field_keys": ["a", "b"],
            "field_set_sha256": canonical_json_hash(["a", "b"]),
        },
        "review": review,
        "evidence_file": {
            "path": evidence_path.name,
            "sha256": digest(evidence_path),
            "records": 1,
        },
        "test_receipts": [{"path": receipt_path.name, "sha256": receipt_hash}],
        "retention": {
            "raw_rows_retained": False,
            "raw_values_retained": False,
            "raw_pii_retained": False,
            "semantic_auto_promoted": False,
        },
    }
    artifact_path = tmp_path / "review.json"
    _write_json(artifact_path, artifact)
    return resource, artifact, evidence_hash, receipt_hash


def test_load_reviews_exposes_independent_hashes_and_feeds_canonical_readiness(tmp_path):
    resource, _, evidence_hash, receipt_hash = _fixture(tmp_path)
    registry = load_reviews(tmp_path, {resource["source_identity"]: resource}, as_of=AS_OF)

    entry = registry.validated_reviews[resource["source_identity"]]
    assert entry.evidence_file_sha256 == digest(tmp_path / "evidence.jsonl.gz")
    assert evidence_hash in registry.evidence_hashes[resource["source_identity"]]
    assert receipt_hash in registry.evidence_hashes[resource["source_identity"]]
    assert registry.receipt_info[resource["source_identity"]][0].status == "passed"
    assert registry.receipt_info[resource["source_identity"]][0].test_count == 1
    assert registry.validation_scope == "artifact_integrity_and_acceptance_shape_only"

    result = readiness_with_reviews(resource, registry, as_of=AS_OF)
    assert result["whole_resource_usable"]
    summary = acceptance_summary_with_reviews([resource], registry, as_of=AS_OF)
    assert summary["first_layer_complete"]
    assert not result["automatic_entity_or_relationship_creation"]


def test_load_reviews_accepts_hash_pinned_registry_manifest(tmp_path):
    resource, _artifact, _, _ = _fixture(tmp_path)
    artifact_path = artifact_path_name()
    _write_json(
        tmp_path / "review-registry.json",
        {
            "contract_version": REGISTRY_CONTRACT_VERSION,
            "reviews": [{"path": artifact_path, "sha256": ""}],
        },
    )
    manifest = tmp_path / "review-registry.json"
    payload = json.loads(manifest.read_text())
    payload["reviews"][0]["sha256"] = digest(tmp_path / artifact_path)
    _write_json(manifest, payload)

    registry = load_reviews(tmp_path, {resource["source_identity"]: resource}, as_of=AS_OF)
    assert list(registry.validated_reviews) == [resource["source_identity"]]


def artifact_path_name() -> str:
    return "review.json"


def test_stale_source_revision_pin_fails_closed(tmp_path):
    resource, _artifact, _, _ = _fixture(tmp_path, review_revision="d" * 64)
    with pytest.raises(ReviewRegistryError, match="REVIEW_SOURCE_REVISION_MISMATCH"):
        load_reviews(tmp_path, {resource["source_identity"]: resource}, as_of=AS_OF)

    valid_tmp = tmp_path / "valid"
    valid_tmp.mkdir()
    valid_resource, _, _, _ = _fixture(valid_tmp)
    registry = load_reviews(
        valid_tmp, {valid_resource["source_identity"]: valid_resource}, as_of=AS_OF
    )
    stale_resource = valid_resource | {"source_revision_sha256": "d" * 64}
    with pytest.raises(ReviewRegistryError, match="REVIEW_SOURCE_REVISION_MISMATCH"):
        readiness_with_reviews(stale_resource, registry, as_of=AS_OF)


def test_review_observation_must_match_resource_observation_time(tmp_path):
    resource, _, _, _ = _fixture(tmp_path)
    resource["source_revision_observed_at"] = "2026-01-01T13:00:00+00:00"

    with pytest.raises(
        ReviewRegistryError,
        match="review_source_observation_timestamp_mismatch",
    ):
        load_reviews(tmp_path, {resource["source_identity"]: resource}, as_of=AS_OF)


def test_expired_review_cannot_promote_even_when_revision_hash_is_unchanged(tmp_path):
    resource, artifact, _, _ = _fixture(tmp_path)
    artifact["review"]["source_observation"]["recheck_by"] = "2026-01-01T12:00:01+00:00"
    _write_json(tmp_path / "review.json", artifact)

    with pytest.raises(ReviewRegistryError, match="review_source_observation_expired"):
        load_reviews(tmp_path, {resource["source_identity"]: resource}, as_of=AS_OF)


def test_expired_review_can_be_loaded_only_for_explicit_pinned_revision_reuse(tmp_path):
    resource, artifact, _, _ = _fixture(tmp_path)
    artifact["review"]["source_observation"]["recheck_by"] = "2026-01-01T12:00:01+00:00"
    _write_json(tmp_path / "review.json", artifact)
    registry = load_reviews(
        tmp_path,
        {resource["source_identity"]: resource},
        as_of=AS_OF,
        freshness_scope=FRESHNESS_PINNED_REVISION,
    )

    result = readiness_with_reviews(
        resource,
        registry,
        as_of=AS_OF,
        freshness_scope=FRESHNESS_PINNED_REVISION,
    )
    assert result["whole_resource_usable"]
    assert result["freshness_scope"] == FRESHNESS_PINNED_REVISION
    assert not result["runtime_recheck_required"]


def test_review_expiry_cannot_exceed_the_bounded_24_hour_window(tmp_path):
    resource, artifact, _, _ = _fixture(tmp_path)
    artifact["review"]["source_observation"]["recheck_by"] = "2026-01-02T12:00:01+00:00"
    _write_json(tmp_path / "review.json", artifact)

    with pytest.raises(ReviewRegistryError, match="review_source_observation_expiry_unbounded"):
        load_reviews(tmp_path, {resource["source_identity"]: resource}, as_of=AS_OF)


def test_missing_evidence_reference_does_not_become_an_approval(tmp_path):
    resource, artifact, _, _ = _fixture(tmp_path)
    artifact["review"]["field_dispositions"][0]["evidence_sha256"] = ["e" * 64]
    _write_json(tmp_path / "review.json", artifact)

    with pytest.raises(ReviewRegistryError, match="REVIEW_EVIDENCE_REFERENCE_MISSING"):
        load_reviews(tmp_path, {resource["source_identity"]: resource}, as_of=AS_OF)


@pytest.mark.parametrize(
    ("receipt_status", "test_status", "expected"),
    [
        ("failed", "failed", "TEST_RECEIPT_FAILED"),
        ("passed", "failed", "TEST_RECEIPT_FAILED"),
    ],
)
def test_forged_or_failed_test_receipts_fail_closed(
    tmp_path, receipt_status, test_status, expected
):
    resource, _, _, _ = _fixture(
        tmp_path,
        receipt_status=receipt_status,
        test_status=test_status,
    )
    with pytest.raises(ReviewRegistryError, match=expected):
        load_reviews(tmp_path, {resource["source_identity"]: resource}, as_of=AS_OF)


def test_test_receipt_hash_mismatch_fails_closed(tmp_path):
    resource, artifact, _, _ = _fixture(tmp_path)
    artifact["test_receipts"][0]["sha256"] = "0" * 64
    _write_json(tmp_path / "review.json", artifact)

    with pytest.raises(ReviewRegistryError, match="TEST_RECEIPT_HASH_MISMATCH"):
        load_reviews(tmp_path, {resource["source_identity"]: resource}, as_of=AS_OF)


def test_evidence_file_hash_mismatch_fails_closed(tmp_path):
    resource, artifact, _, _ = _fixture(tmp_path)
    artifact["evidence_file"]["sha256"] = "0" * 64
    _write_json(tmp_path / "review.json", artifact)

    with pytest.raises(ReviewRegistryError, match="EVIDENCE_FILE_HASH_MISMATCH"):
        load_reviews(tmp_path, {resource["source_identity"]: resource}, as_of=AS_OF)


def test_evidence_path_escape_fails_closed(tmp_path):
    resource, artifact, _, _ = _fixture(tmp_path)
    artifact["evidence_file"]["path"] = "../evidence.jsonl.gz"
    _write_json(tmp_path / "review.json", artifact)

    with pytest.raises(ReviewRegistryError, match="EVIDENCE_PATH_INVALID"):
        load_reviews(tmp_path, {resource["source_identity"]: resource}, as_of=AS_OF)


def test_test_receipt_path_escape_fails_closed(tmp_path):
    resource, artifact, _, _ = _fixture(tmp_path)
    artifact["test_receipts"][0]["path"] = "../mapping-tests.json"
    _write_json(tmp_path / "review.json", artifact)

    with pytest.raises(ReviewRegistryError, match="TEST_RECEIPT_PATH_INVALID"):
        load_reviews(tmp_path, {resource["source_identity"]: resource}, as_of=AS_OF)


def test_review_field_set_pin_must_match_exact_resource_set(tmp_path):
    resource, artifact, _, _ = _fixture(tmp_path)
    artifact["resource_pin"]["field_keys"] = ["a", "c"]
    artifact["resource_pin"]["field_set_sha256"] = canonical_json_hash(["a", "c"])
    _write_json(tmp_path / "review.json", artifact)

    with pytest.raises(ReviewRegistryError, match="REVIEW_FIELD_SET_MISMATCH"):
        load_reviews(tmp_path, {resource["source_identity"]: resource}, as_of=AS_OF)


def test_incomplete_unreviewed_resource_remains_unresolved(tmp_path):
    reviewed, _, _, _ = _fixture(tmp_path)
    incomplete = {
        "source_identity": "source:incomplete",
        "catalog_record_sha256": "f" * 64,
        "source_revision_sha256": None,
        "field_keys": [],
        "verified_evidence_sha256": [],
        "access_status": "verified_data",
        "structure_status": "fully_bound",
        "current_revision_verified": False,
    }
    resources = {
        reviewed["source_identity"]: reviewed,
        incomplete["source_identity"]: incomplete,
    }
    registry = load_reviews(tmp_path, resources, as_of=AS_OF)

    summary = acceptance_summary_with_reviews(resources, registry, as_of=AS_OF)
    assert summary["whole_resource_usable"] == 1
    assert summary["unresolved_resource_records"] == 1
    assert not summary["first_layer_complete"]
    unresolved = readiness_with_reviews(incomplete, registry, as_of=AS_OF)
    assert not unresolved["whole_resource_usable"]
    assert "whole_resource_semantic_review_missing" in unresolved["unresolved"]


def test_raw_value_retention_is_rejected(tmp_path):
    resource, artifact, _, _ = _fixture(tmp_path)
    evidence_path = tmp_path / "evidence.jsonl.gz"
    evidence_record = {
        "source_identity": resource["source_identity"],
        "catalog_record_sha256": resource["catalog_record_sha256"],
        "source_revision_sha256": resource["source_revision_sha256"],
        "evidence_kind": "bad-fixture",
        "raw_values": ["must-not-be-retained"],
    }
    write_rows(evidence_path, [evidence_record])
    artifact["evidence_file"]["sha256"] = digest(evidence_path)
    artifact["review"]["field_dispositions"][0]["evidence_sha256"] = [
        evidence_row_hash(evidence_record)
    ]
    _write_json(tmp_path / "review.json", artifact)

    with pytest.raises(ReviewRegistryError, match="EVIDENCE_RETENTION_INVALID"):
        load_reviews(tmp_path, {resource["source_identity"]: resource}, as_of=AS_OF)
