import gzip
import json

import pytest
from releases.native_stack_r1.source_foundation_acceptance import (
    FRESHNESS_PINNED_REVISION,
    SEMANTIC_ASPECTS,
    acceptance_summary,
    digest,
    exact_coverage,
    readiness,
    rows,
    verify_artifact,
)

from cpdi_contracts import canonical_json_hash

OBSERVED_AT = "2026-01-01T12:00:00+00:00"
AS_OF = "2026-01-02T00:00:00+00:00"
RECHECK_BY = "2026-01-02T11:59:59+00:00"


def resource():
    return {
        "source_identity": "source:dataset",
        "catalog_record_sha256": "a" * 64,
        "source_revision_sha256": "c" * 64,
        "source_revision_observed_at": OBSERVED_AT,
        "revision_verification_scope": "at_recorded_observation_time_only",
        "response_identity_verified": True,
        "field_keys": ["a", "b"],
        "verified_evidence_sha256": ["b" * 64],
        "access_status": "verified_data",
        "structure_status": "fully_bound",
        "current_revision_verified": True,
    }


def review():
    return {
        "source_identity": "source:dataset",
        "catalog_record_sha256": "a" * 64,
        "source_revision_sha256": "c" * 64,
        "source_observation": {
            "source_revision_observed_at": OBSERVED_AT,
            "revision_verified_as_of": OBSERVED_AT,
            "source_revision_sha256": "c" * 64,
            "field_set_sha256": canonical_json_hash(["a", "b"]),
            "recheck_by": RECHECK_BY,
            "runtime_recheck_required": True,
        },
        "reviewer": "test-only-reviewer",
        "scope": "whole_resource",
        "status": "reviewed",
        "auto_create_canonical_entities": False,
        "field_dispositions": [
            {
                "source_field_key": key,
                "disposition": "mapped",
                "rule": "fixture explicit rule",
                "target_concept": "FixtureObservation",
                "evidence_sha256": ["b" * 64],
            }
            for key in ("a", "b")
        ],
        "aspects": {
            name: {
                "status": "resolved",
                "rule": "fixture explicit rule",
                "evidence_sha256": ["b" * 64],
            }
            for name in SEMANTIC_ASPECTS
        },
        "test_receipt_sha256": ["b" * 64],
    }


def test_complete_synthetic_review_is_not_auto_entity_authority():
    result = readiness(resource(), review(), as_of=AS_OF)
    assert result["whole_resource_usable"]
    assert result["runtime_recheck_required"]
    assert result["source_revision_observed_at"] == OBSERVED_AT
    assert not result["automatic_entity_or_relationship_creation"]


def test_structure_and_existing_projection_do_not_approve_whole_dataset():
    item = resource() | {"existing_projection_ids": ["narrow-projection/1"]}
    result = readiness(item)
    assert result["existing_projection_ids"] == ["narrow-projection/1"]
    assert not result["whole_resource_usable"]
    assert "whole_resource_semantic_review_missing" in result["unresolved"]


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("catalog_record_sha256", "c" * 64),
        ("source_revision_sha256", "d" * 64),
        ("source_identity", "other:dataset"),
        ("status", "candidate"),
        ("scope", "projection"),
        ("aspects", {}),
        ("field_dispositions", []),
        ("field_dispositions", "not-an-array"),
        ("auto_create_canonical_entities", True),
        ("test_receipt_sha256", []),
        ("test_receipt_sha256", None),
    ],
)
def test_incomplete_or_unpinned_review_fails_closed(key, value):
    assert not readiness(resource(), review() | {key: value}, as_of=AS_OF)["whole_resource_usable"]


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("access_status", "http_200_metadata_only"),
        ("structure_status", "historical_profile"),
        ("current_revision_verified", False),
        ("verified_evidence_sha256", []),
    ],
)
def test_stale_or_unavailable_observations_cannot_pass(key, value):
    assert not readiness(resource() | {key: value}, review(), as_of=AS_OF)["whole_resource_usable"]


def test_expired_review_cannot_promote_a_frozen_revision():
    approval = review()
    approval["source_observation"]["recheck_by"] = "2026-01-01T12:00:01+00:00"
    result = readiness(resource(), approval, as_of=AS_OF)
    assert not result["whole_resource_usable"]
    assert "review_source_observation_expired" in result["unresolved"]


def test_expired_review_can_reuse_an_immutable_pinned_revision_historically():
    approval = review()
    approval["source_observation"]["recheck_by"] = "2026-01-01T12:00:01+00:00"
    result = readiness(
        resource(),
        approval,
        as_of=AS_OF,
        freshness_scope=FRESHNESS_PINNED_REVISION,
    )
    assert result["whole_resource_usable"]
    assert result["freshness_scope"] == FRESHNESS_PINNED_REVISION
    assert not result["runtime_recheck_required"]


def test_review_observation_requires_verified_resource_identity_and_scope():
    approval = review()
    assert not readiness(resource() | {"response_identity_verified": False}, approval, as_of=AS_OF)[
        "whole_resource_usable"
    ]
    assert not readiness(
        resource() | {"revision_verification_scope": "catalog_build_time"},
        approval,
        as_of=AS_OF,
    )["whole_resource_usable"]


def test_unknown_and_unjustified_not_applicable_cannot_hide_missing_semantics():
    approval = review()
    approval["aspects"]["time_semantics"] = {"status": "not_applicable", "rule": ""}
    assert not readiness(resource(), approval, as_of=AS_OF)["whole_resource_usable"]
    approval["aspects"]["time_semantics"] = {
        "status": "unknown",
        "rule": "date-shaped values are not event meaning",
        "evidence_sha256": ["b" * 64],
    }
    assert not readiness(resource(), approval, as_of=AS_OF)["whole_resource_usable"]


def test_coverage_does_not_coalesce_duplicate_outputs():
    result = exact_coverage(["a", "b"], ["a", "a", "c"])
    assert result["status"] == "fail"
    assert result["missing"] == ["b"]
    assert result["unexpected"] == ["c"]
    assert result["duplicates"] == ["a"]
    with pytest.raises(ValueError, match="DUPLICATE_EXPECTED"):
        exact_coverage(["a", "a"], ["a"])


def test_duplicate_field_review_does_not_hide_unmapped_column():
    approval = review()
    approval["field_dispositions"][1] = approval["field_dispositions"][0].copy()
    assert not readiness(resource(), approval, as_of=AS_OF)["whole_resource_usable"]


def test_nondata_requires_review_and_link_enumeration_not_an_access_error():
    disposition = {
        "source_identity": "source:dataset",
        "catalog_record_sha256": "a" * 64,
        "status": "reviewed_nondata",
        "kind": "metadata_record",
        "reviewer": "test-only-reviewer",
        "reason": "fixture document with no unresolved distributions",
        "linked_data_accounted_for": True,
        "evidence_sha256": ["b" * 64],
    }
    summary = acceptance_summary([resource()], nondata_dispositions=[disposition])
    assert summary["first_layer_complete"]
    assert summary["reviewed_nondata_resources"] == 1
    assert summary["whole_resource_usable"] == 0
    for delta in (
        {"linked_data_accounted_for": False},
        {"kind": "blocked_access"},
        {"evidence_sha256": ["c" * 64]},
    ):
        summary = acceptance_summary([resource()], nondata_dispositions=[disposition | delta])
        assert not summary["first_layer_complete"]


def test_completion_never_from_empty_or_partially_reviewed_inventory():
    assert not acceptance_summary([])["first_layer_complete"]
    second = resource() | {"source_identity": "source:other"}
    summary = acceptance_summary([resource(), second], [review()], as_of=AS_OF)
    assert summary["whole_resource_usable"] == 1
    assert summary["unresolved_resource_records"] == 1
    assert not summary["first_layer_complete"]


def test_reviewer_or_resource_duplicates_are_errors():
    with pytest.raises(ValueError, match="DUPLICATE_RESOURCE"):
        acceptance_summary([resource(), resource()])
    with pytest.raises(ValueError, match="DUPLICATE_REVIEW"):
        acceptance_summary([resource()], [review(), review()], as_of=AS_OF)
    with pytest.raises(ValueError, match="ABSENT_RESOURCE"):
        acceptance_summary([], [review()], as_of=AS_OF)


def test_artifact_bytes_count_and_safe_path_are_independent(tmp_path):
    target = tmp_path / "ledger.jsonl.gz"
    with gzip.open(target, "wt") as stream:
        stream.write(json.dumps({"source_identity": "source:a"}) + "\n")
    assert verify_artifact(tmp_path, target.name, digest(target), 1) == target
    with pytest.raises(ValueError, match="COUNT_MISMATCH"):
        verify_artifact(tmp_path, target.name, digest(target), 2)
    with pytest.raises(ValueError, match="HASH_MISMATCH"):
        verify_artifact(tmp_path, target.name, "0" * 64, 1)
    with pytest.raises(ValueError, match="REFERENCE_INVALID"):
        verify_artifact(tmp_path, "../elsewhere", "0" * 64, 1)


def test_partial_jsonl_line_is_not_a_finished_record(tmp_path):
    target = tmp_path / "ledger.jsonl.gz"
    with gzip.open(target, "wt") as stream:
        stream.write('{"source_identity":"a"}')
    with pytest.raises(ValueError, match="FRAMING"):
        list(rows(target))
