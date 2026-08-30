from pilot.build_normalized_catalog import (
    canonicalize_batch_rows,
    nullable_float,
    raw_dataset_id,
    walk_policy_violations,
)


def test_canonicalizes_mixed_dataset_and_object_id_spellings():
    field_hash = "a" * 64
    evidence_hash = "b" * 64
    rows = {
        "datasets": [{"dataset_id": "datos_gov_co:abcd-1234", "canonical_dataset_id": "abcd-1234", "batch_number": "01"}],
        "fields": [{"dataset_id": "datos_gov_co:abcd-1234", "field_id": f"field:datos_gov_co:abcd-1234:{field_hash}", "source_field_key_sha256": field_hash, "reference_matches": {}}],
        "candidates": [{"dataset_id": "abcd-1234", "field_id": f"field:datos_gov_co:abcd-1234:{field_hash}", "candidate_id": "candidate:old", "candidate_type": "field_role", "canonical_value": "identifier_candidate", "evidence_hash": evidence_hash}],
        "joins": [{"left_dataset_id": "datos_gov_co:abcd-1234", "left_field_id": f"field:datos_gov_co:abcd-1234:{field_hash}", "join_id": "join:old", "right_reference": "generic_identifier", "join_kind": "identifier_candidate", "evidence_hash": evidence_hash}],
        "issues": [{"dataset_id": "datos_gov_co:abcd-1234", "field_id": f"field:datos_gov_co:abcd-1234:{field_hash}", "issue_id": "issue:old", "issue_type": "review", "evidence_hash": evidence_hash}],
    }

    canonicalize_batch_rows(rows)

    assert rows["datasets"][0]["dataset_id"] == "abcd-1234"
    assert rows["datasets"][0]["canonical_dataset_id"] == "datos_gov_co:abcd-1234"
    assert rows["datasets"][0]["batch_number"] == 1
    assert rows["fields"][0]["field_id"] == f"field:abcd-1234:{field_hash}"
    assert rows["candidates"][0]["field_id"] == f"field:abcd-1234:{field_hash}"
    assert rows["joins"][0]["left_dataset_id"] == "abcd-1234"
    assert rows["issues"][0]["auto_usable"] is False


def test_normalizes_ordinal_and_numeric_confidence():
    assert nullable_float("low") == 0.25
    assert nullable_float("medium") == 0.5
    assert nullable_float("high") == 0.75
    assert nullable_float({"level": "high", "score": 0.9}) == 0.9
    assert nullable_float("none") is None


def test_retention_policy_detects_raw_values_and_email_addresses():
    violations = list(walk_policy_violations({"raw_values": ["secret"], "detail": "person@example.com"}))
    assert any("banned retained key" in item for item in violations)
    assert any("email-like raw value" in item for item in violations)


def test_raw_dataset_id_is_idempotent():
    assert raw_dataset_id("datos_gov_co:abcd-1234") == "abcd-1234"
    assert raw_dataset_id("abcd-1234") == "abcd-1234"
