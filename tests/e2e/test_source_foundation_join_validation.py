from __future__ import annotations

import gzip
import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest
from releases.native_stack_r1.source_foundation_join_validation import (
    _live_profile_index,
    build_validation,
    reference_dictionary_profile,
    validate_join_candidates,
)
from releases.native_stack_r1.source_foundation_verify import verify_component

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = REPO_ROOT / "releases" / "native_stack_r1" / "data"
SOURCE_ROOT = DATA_ROOT / "source-foundation"
REFERENCE_PATH = DATA_ROOT / "geography" / "divipola-observed-2024-12-30.json"
REFERENCE_MANIFEST_PATH = DATA_ROOT / "geography" / "manifest.json"


def _reference_profile() -> dict:
    reference = json.loads(REFERENCE_PATH.read_text(encoding="utf-8"))
    manifest = json.loads(REFERENCE_MANIFEST_PATH.read_text(encoding="utf-8"))
    return reference_dictionary_profile(reference, manifest)


def _field_key(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def _ownership(
    identity: str,
    field_key: str,
    *,
    observed_type: str | None = "text",
    live_type_counts: dict[str, int] | None = None,
    live_sampling_strategy: str | None = None,
    source_native_presence: dict[str, object] | None = None,
) -> dict:
    result = {
        "source_identity": identity,
        "source_field_key_sha256": field_key,
        "observed_type": observed_type,
        "observed_type_counts": {"text": 4} if observed_type == "text" else {},
        "sample_rows_observed": 4,
        "binding_evidence_sha256": "a" * 64,
        "evidence_kind": "exact_legacy_field_profile",
        "historical_evidence_available": True,
        "auto_usable": False,
    }
    if live_type_counts is not None:
        result.update(
            {
                "evidence_kind": "live_bounded_field_profile",
                "live_metadata_revision_stable": True,
                "live_non_null_values_observed": sum(
                    count for key, count in live_type_counts.items() if key != "null"
                ),
                "live_observed_type_counts": live_type_counts,
                "live_presence_counts": {},
                "live_sample_occurrences": sum(live_type_counts.values()),
            }
        )
        if live_sampling_strategy is not None:
            result["live_sampling_strategy"] = live_sampling_strategy
        if source_native_presence is not None:
            result["source_native_presence"] = source_native_presence
    return result


def _profile(
    identity: str,
    field_key: str,
    *,
    observed_type: str = "text",
    non_null: int = 4,
    distinct: int = 4,
    schema_revision_uncertain: bool = True,
) -> dict:
    return {
        "source_identity": identity,
        "source_field_key_sha256": field_key,
        "observed_type": observed_type,
        "observed_type_counts": {observed_type: non_null},
        "field_non_null_value_count": non_null,
        "field_distinct_value_count": distinct,
        "field_null_fraction": 0.0,
        "row_sample_count": non_null,
        "historical_field_evidence_sha256": "b" * 64,
        "schema_revision_status": "uncertain" if schema_revision_uncertain else "stable",
        "schema_revision_uncertain": schema_revision_uncertain,
    }


def _candidate(
    identity: str,
    field_key: str,
    *,
    right_reference: str = "divipola_department_code",
    tested: int = 4,
    matched: int = 4,
    ratio: float = 1.0,
    join_suffix: str = "candidate",
) -> dict:
    return {
        "join_id": f"join:{_field_key(join_suffix)}",
        "source_identity": identity,
        "dataset_id": identity.rsplit(":", 1)[-1],
        "left_field_key_sha256": field_key,
        "historical_source_field_key_sha256": "c" * 64,
        "right_reference": right_reference,
        "join_kind": "reference_match",
        "tested_count": tested,
        "matched_count": matched,
        "observed_match_ratio": ratio,
        "evidence_sha256": "d" * 64,
    }


def _validate_fixture(candidates, ownership, profiles):
    return validate_join_candidates(
        candidates,
        field_ownership={
            (row["source_identity"], row["source_field_key_sha256"]): row for row in ownership
        },
        field_profiles={
            (row["source_identity"], row["source_field_key_sha256"]): row for row in profiles
        },
        reference_profile=_reference_profile(),
    )


@pytest.mark.retained_data("source-foundation")
def test_real_release_emits_exact_9107_rows_and_keeps_seven_unresolved(tmp_path):
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"
    first = build_validation(DATA_ROOT, first_dir)
    second = build_validation(DATA_ROOT, second_dir)

    assert first == second
    assert verify_component(first_dir)["status"] == "pass"
    assert first["version"] == first["schema_version"]
    assert first["raw_rows_retained"] is False
    assert first["semantic_auto_promoted"] is False
    assert first["coverage"]["candidate_count"] == 9107
    assert first["coverage"]["join_disposition_counts"] == {
        "insufficient_evidence": 7,
        "review_required": 9100,
    }
    assert first["coverage"]["validation_state_counts"] == {
        "blocked_unbound_field": 7,
        "scoped_review_required": 9100,
    }
    assert first["coverage"]["approved_join_count"] == 0
    assert not first["coverage"]["global_key_uniqueness_proven"]
    assert not first["coverage"]["temporal_compatibility_proven"]

    first_bytes = (first_dir / "candidate-dispositions.jsonl.gz").read_bytes()
    second_bytes = (second_dir / "candidate-dispositions.jsonl.gz").read_bytes()
    assert first_bytes == second_bytes
    with gzip.open(first_dir / "candidate-dispositions.jsonl.gz", "rt", encoding="utf-8") as stream:
        records = [json.loads(line) for line in stream]
    assert len(records) == 9107
    assert len({record["join_id"] for record in records}) == 9107
    assert Counter(record["join_disposition"] for record in records) == Counter(
        first["coverage"]["join_disposition_counts"]
    )
    assert (
        sum(
            record["checks"]["field_profile"]["source"] == "field_ownership_live_aggregate"
            for record in records
        )
        > 0
    )
    assert all(not record["auto_usable"] for record in records)
    assert all(not record["semantic_auto_promoted"] for record in records)


def test_current_live_ownership_aggregate_overrides_stale_format_signal():
    identity = "www.datos.gov.co:abcd-1234"
    field_key = _field_key("source-field")
    candidate = _candidate(identity, field_key, right_reference="divipola_department_name")
    result = _validate_fixture(
        [candidate],
        [
            _ownership(
                identity,
                field_key,
                observed_type="integer",
                live_type_counts={"string": 4},
            )
        ],
        [_profile(identity, field_key, observed_type="integer")],
    )

    record = result["records"][0]
    assert record["checks"]["field_profile"]["source"] == "field_ownership_live_aggregate"
    assert record["checks"]["sampled_lexical_format"]["observed_type"] == "text"
    assert record["checks"]["field_profile"]["historical_evidence_sha256"] == "b" * 64
    assert record["checks"]["field_profile"]["live_evidence_sha256"] == "a" * 64
    assert record["join_disposition"] == "review_required"


def test_sample_membership_and_cardinality_do_not_prove_global_join_safety():
    identity = "www.datos.gov.co:abcd-1234"
    field_key = _field_key("reused-code")
    result = _validate_fixture(
        [_candidate(identity, field_key)],
        [_ownership(identity, field_key)],
        [_profile(identity, field_key, non_null=4, distinct=2)],
    )
    record = result["records"][0]

    assert record["checks"]["sampled_membership"]["status"] == "sampled_full_membership"
    assert not record["checks"]["sampled_membership"]["global_membership_proven"]
    assert record["checks"]["sampled_cardinality"]["status"] == "sample_duplicates_observed"
    assert record["checks"]["sampled_cardinality"]["global_key_uniqueness"] == "not_proven"
    assert record["checks"]["global_key_uniqueness"]["status"] == "not_proven"
    assert record["checks"]["temporal_compatibility"]["status"] == "not_validated"
    assert record["join_disposition"] == "review_required"
    assert "EXPECTED_CARDINALITY_CONTRACT" in {
        item["code"] for item in record["remaining_requirements"]
    }


def test_many_to_one_repeated_left_keys_do_not_require_left_uniqueness():
    identity = "www.datos.gov.co:abcd-1234"
    field_key = _field_key("repeated-municipality-code")
    candidate = _candidate(
        identity,
        field_key,
        right_reference="divipola_municipality_code",
        join_suffix="many-to-one-repeated-left",
    )
    candidate["expected_cardinality"] = "many_to_one"
    result = _validate_fixture(
        [candidate],
        [_ownership(identity, field_key)],
        [_profile(identity, field_key, non_null=4, distinct=2)],
    )
    record = result["records"][0]
    contract = record["checks"]["cardinality_contract"]
    requirement_codes = {item["code"] for item in record["remaining_requirements"]}

    assert contract["status"] == "declared"
    assert contract["expected_cardinality"] == "many_to_one"
    assert contract["left_key_uniqueness"] == {
        "required": False,
        "status": "not_required_for_declared_many_to_one",
    }
    assert contract["right_dictionary_key_uniqueness"]["status"] == (
        "verified_reference_key_unique"
    )
    assert contract["per_row_runtime_validation"] == {
        "required": True,
        "status": "required_before_execution",
    }
    assert record["checks"]["global_key_uniqueness"]["status"] == (
        "not_required_for_declared_many_to_one"
    )
    assert "LEFT_KEY_UNIQUENESS_FOR_ONE_TO_ONE" not in requirement_codes
    assert "REVIEW_OBSERVED_DUPLICATES" not in requirement_codes
    assert "EXPECTED_CARDINALITY_CONTRACT" in requirement_codes
    assert record["join_disposition"] == "review_required"
    assert not record["auto_usable"]
    assert not record["semantic_auto_promoted"]


def test_native_presence_and_targeted_samples_stay_out_of_representative_estimates():
    identity = "www.datos.gov.co:abcd-1234"
    field_key = _field_key("sparse-code")
    result = _validate_fixture(
        [_candidate(identity, field_key)],
        [
            _ownership(
                identity,
                field_key,
                live_type_counts={"string": 4},
                live_sampling_strategy="bounded_plus_targeted_non_null_not_representative",
                source_native_presence={
                    "total_rows": 100,
                    "non_null_count": 5,
                    "null_count": 95,
                    "method": "source_native_non_null_count",
                    "body_sha256": "e" * 64,
                },
            )
        ],
        [_profile(identity, field_key, non_null=4, distinct=2)],
    )
    record = result["records"][0]

    assert record["checks"]["source_native_presence"]["status"] == ("source_native_presence_only")
    assert record["checks"]["source_native_presence"]["non_null_count"] == 5
    assert record["checks"]["sampled_cardinality"]["sample_non_null_count"] == 4
    assert record["checks"]["sampled_cardinality"]["sample_distinct_count"] == 2
    assert record["checks"]["sampled_cardinality"]["targeted_sample_excluded"]
    assert not record["checks"]["sampled_cardinality"][
        "source_native_presence_used_for_cardinality"
    ]
    assert record["checks"]["sampled_null_rate"]["targeted_sample_excluded"]
    assert "TARGETED_SAMPLE_SCOPE" in {item["code"] for item in record["remaining_requirements"]}


def test_gap_profile_targeted_windows_are_lexical_only_and_native_presence_only():
    identity = "www.datos.gov.co:abcd-1234"
    field_key = _field_key("gap-field")
    profile = {
        "source_identity": identity,
        "metadata_revision_stable": True,
        "field_key_bindings": [{"field_name": "gap_field", "field_key_utf8sha256": field_key}],
        "sample_windows": [
            {
                "request_sha256": "1" * 64,
                "field_profiles": [
                    {
                        "field_name": "gap_field",
                        "sample_count": 2,
                        "distinct_count": 2,
                        "null_count": 1,
                        "typecounts": {"null": 1, "string": 1},
                        "shape_profile": {"null": 1, "string:1-8": 1},
                    }
                ],
            }
        ],
        "targeted_sample_windows": [
            {
                "request_sha256": "2" * 64,
                "source_field_key": "gap_field",
                "field_profiles": [
                    {
                        "field_name": "gap_field",
                        "sample_count": 3,
                        "distinct_count": 3,
                        "null_count": 0,
                        "typecounts": {"string": 3},
                        "shape_profile": {"string:1-8": 3},
                    }
                ],
            }
        ],
        "global_presence": [
            {
                "method": "source_native_non_null_count",
                "body_sha256": "f" * 64,
                "total_rows": 100,
                "fields": [{"name": "gap_field", "non_null_count": 5, "null_count": 95}],
            }
        ],
    }
    indexed = _live_profile_index([profile])[(identity, field_key)]

    assert indexed["sampling_strategy"] == ("bounded_plus_targeted_non_null_not_representative")
    assert indexed["representative_sample_occurrences"] == 2
    assert indexed["representative_distinct_count_max"] == 2
    assert indexed["representative_null_fraction"] == 0.5
    assert indexed["lexical_non_null_values_observed"] == 4
    assert indexed["source_native_presence"]["status"] == "source_native_presence_only"
    assert indexed["source_native_presence"]["global_key_uniqueness"] == "not_proven"


def test_name_reference_requires_parent_composite_and_exposes_ambiguity():
    identity = "www.datos.gov.co:abcd-1234"
    field_key = _field_key("municipality-name")
    result = _validate_fixture(
        [
            _candidate(
                identity,
                field_key,
                right_reference="divipola_municipality_name",
                join_suffix="municipality-name",
            )
        ],
        [_ownership(identity, field_key)],
        [_profile(identity, field_key)],
    )
    record = result["records"][0]
    reference_check = record["checks"]["reference_dictionary"]
    requirement_codes = {item["code"] for item in record["remaining_requirements"]}

    assert reference_check["status"] == "verified_reference_name_dictionary_ambiguous"
    assert reference_check["name_only_identity"] == "ambiguous"
    assert reference_check["global_key_unique"] is False
    assert reference_check["composite_parent_key"] == {
        "required": True,
        "status": "unique_in_reference",
        "duplicate_buckets": 0,
    }
    assert "NO_NAME_ONLY_GEOGRAPHY_JOIN" in requirement_codes
    assert "COMPOSITE_PARENT_DISAMBIGUATION" in requirement_codes
    assert record["join_disposition"] == "review_required"


def test_invalid_sample_and_unbound_field_are_insufficient_evidence():
    identity = "www.datos.gov.co:abcd-1234"
    bound_key = _field_key("bound")
    orphan_key = _field_key("orphan")
    invalid = _candidate(
        identity,
        bound_key,
        tested=3,
        matched=1,
        ratio=0.9,
        join_suffix="invalid-sample",
    )
    orphan = _candidate(identity, orphan_key, join_suffix="orphan")
    result = _validate_fixture(
        [invalid, orphan],
        [_ownership(identity, bound_key)],
        [_profile(identity, bound_key)],
    )
    by_id = {record["join_id"]: record for record in result["records"]}

    assert by_id[invalid["join_id"]]["validation_state"] == "blocked_invalid_sample_evidence"
    assert by_id[invalid["join_id"]]["join_disposition"] == "insufficient_evidence"
    assert (
        by_id[invalid["join_id"]]["checks"]["sampled_membership"]["status"]
        == "ratio_count_mismatch"
    )
    assert by_id[orphan["join_id"]]["validation_state"] == "blocked_unbound_field"
    assert by_id[orphan["join_id"]]["join_disposition"] == "insufficient_evidence"


def test_duplicate_join_ids_are_rejected_without_coalescing():
    identity = "www.datos.gov.co:abcd-1234"
    field_key = _field_key("duplicate")
    candidate = _candidate(identity, field_key)
    with pytest.raises(ValueError, match="DUPLICATE_JOIN_ID"):
        _validate_fixture(
            [candidate, dict(candidate)],
            [_ownership(identity, field_key)],
            [_profile(identity, field_key)],
        )
