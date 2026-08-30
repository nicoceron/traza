from pilot.merge_duplicate_content_audit import classify_group, normalize_dataset_fingerprint


def fingerprint(
    dataset_id,
    *,
    status="full_hashed",
    row_count=10,
    full_hash="full-a",
    sample_hash="sample-a",
    schema_hash="schema-a",
):
    return {
        "dataset_fingerprint_id": f"fingerprint:{dataset_id}",
        "dataset_id": dataset_id,
        "dataset_status": status,
        "row_count": row_count,
        "observed_field_signature": schema_hash,
        "full_content_hash": full_hash,
        "combined_sample_hash": sample_hash,
        "metadata_lineage_claims_untrusted": {},
        "retrieved_at": "2026-08-26T00:00:00Z",
    }


def group(*dataset_ids):
    return {
        "duplicate_group_id": "duplicate_group:test",
        "group_rank": 1,
        "member_count": len(dataset_ids),
        "dataset_ids": list(dataset_ids),
    }


def test_verified_full_duplicate_is_only_manual_candidate_with_one_lineage():
    records = [fingerprint("aaaa-1111"), fingerprint("bbbb-2222")]
    review = classify_group(
        group("aaaa-1111", "bbbb-2222"),
        records,
        None,
        {"aaaa-1111": "owner_id:one", "bbbb-2222": "owner_id:one"},
    )
    assert review["group_verdict"] == "verified_full_content_duplicate"
    assert review["deletion_disposition"] == "manual_consolidation_candidate"


def test_identical_content_from_distinct_publishers_is_not_delete_candidate():
    records = [fingerprint("aaaa-1111"), fingerprint("bbbb-2222")]
    review = classify_group(
        group("aaaa-1111", "bbbb-2222"),
        records,
        None,
        {"aaaa-1111": "owner_id:one", "bbbb-2222": "owner_id:two"},
    )
    assert review["group_verdict"] == "verified_full_content_duplicate"
    assert review["deletion_disposition"] == "do_not_delete"


def test_different_live_counts_prove_same_schema_different_data():
    records = [
        fingerprint("aaaa-1111", row_count=10, full_hash=None),
        fingerprint("bbbb-2222", row_count=11, full_hash=None),
    ]
    review = classify_group(group("aaaa-1111", "bbbb-2222"), records, None)
    assert review["group_verdict"] == "same_schema_different_data"
    assert review["deletion_disposition"] == "do_not_delete"


def test_distinct_complete_hashes_prove_same_schema_different_data():
    records = [
        fingerprint("aaaa-1111", full_hash="full-a"),
        fingerprint("bbbb-2222", full_hash="full-b"),
    ]
    review = classify_group(group("aaaa-1111", "bbbb-2222"), records, None)
    assert review["group_verdict"] == "same_schema_different_data"
    assert review["deletion_disposition"] == "do_not_delete"


def test_matching_samples_do_not_claim_verified_full_duplicate():
    records = [
        fingerprint("aaaa-1111", status="sampled", full_hash=None),
        fingerprint("bbbb-2222", status="sampled", full_hash=None),
    ]
    review = classify_group(group("aaaa-1111", "bbbb-2222"), records, None)
    assert review["group_verdict"] == "strong_sample_duplicate_unverified_full"
    assert review["deletion_disposition"] == "do_not_delete"


def test_blocked_group_stays_inconclusive():
    records = [
        fingerprint("aaaa-1111", status="blocked", row_count=None, full_hash=None, sample_hash=None),
        fingerprint("bbbb-2222", status="blocked", row_count=None, full_hash=None, sample_hash=None),
    ]
    review = classify_group(group("aaaa-1111", "bbbb-2222"), records, None)
    assert review["group_verdict"] == "blocked"
    assert review["deletion_disposition"] == "inconclusive"


def test_mixed_group_queue_names_only_safe_full_duplicate_subcluster():
    records = [
        fingerprint("aaaa-1111", full_hash="same"),
        fingerprint("bbbb-2222", full_hash="same"),
        fingerprint("cccc-3333", full_hash="different"),
    ]
    review = classify_group(
        group("aaaa-1111", "bbbb-2222", "cccc-3333"),
        records,
        None,
        {
            "aaaa-1111": "owner_id:one",
            "bbbb-2222": "owner_id:one",
            "cccc-3333": "owner_id:two",
        },
    )
    assert review["group_verdict"] == "mixed_full_duplicate_clusters"
    assert review["deletion_disposition"] == "manual_consolidation_candidate"
    assert len(review["consolidation_candidate_clusters"]) == 1
    assert review["consolidation_candidate_clusters"][0]["dataset_ids"] == [
        "aaaa-1111",
        "bbbb-2222",
    ]


def test_above_cap_prefix_hash_is_removed_and_sample_evidence_preserved():
    normalized = normalize_dataset_fingerprint(
        {
            "dataset_id": "aaaa-1111",
            "duplicate_group_id": "duplicate_group:test",
            "group_rank": 1,
            "dataset_status": "partial",
            "row_count": 6000,
            "combined_sample_hash": "sample",
            "full_content_hash": "invalid-prefix-hash",
            "full_hash_rows": 5000,
        },
        worker=1,
        full_hash_row_limit=5000,
    )
    assert normalized["dataset_status"] == "sampled"
    assert normalized["full_content_hash"] is None
    assert normalized["full_hash_rows"] == 0
