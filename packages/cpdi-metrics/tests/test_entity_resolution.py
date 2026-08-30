from __future__ import annotations

import json
from dataclasses import replace

import pytest

from cpdi_contracts import ContractViolation
from cpdi_metrics import (
    ENTITY_RESOLUTION_SPLINK_VERSION,
    EntityResolutionObservation,
    normalize_legal_entity_name,
    resolve_entity_match_candidates,
)

KEY = b"entity-resolution-test-key-32bytes"


def observation(
    source: str,
    record: str,
    name: str,
    *,
    identifier: str | None,
    scheme: str | None = "NIT_CO",
    department: str | None = "ANTIOQUIA",
    city: str | None = "MEDELLIN",
    ciiu: str | None = "6201",
) -> EntityResolutionObservation:
    return EntityResolutionObservation(
        source_system_id=source,
        source_asset_id=f"asset-{source}",
        source_revision_id=f"revision-{source}",
        source_record_id=record,
        evidence_id=f"evidence-{source}",
        legal_name=name,
        identifier_scheme=scheme if identifier is not None else None,
        identifier_value=identifier,
        department=department,
        city=city,
        ciiu=ciiu,
    )


def test_splink_candidates_are_opaque_review_only_and_block_identifier_conflicts() -> None:
    observations = [
        observation("supersoc", "company-a", "Ácme Colombia S.A.S.", identifier="900111222"),
        observation(
            "secop",
            "buyer-a",
            "ACME COLOMBIA SAS",
            identifier="900111222",
            department=None,
            city=None,
            ciiu=None,
        ),
        observation("rues", "company-b", "Acme Colombia Ltda", identifier="900333444"),
        observation(
            "provider",
            "provider-c",
            "Acme Colombiax",
            identifier="provider-77",
            scheme="SECOP_PROVIDER_CODE",
        ),
    ]

    batch = resolve_entity_match_candidates(observations, token_key=KEY)

    assert batch.observation_count == 4
    assert batch.comparison_count >= len(batch.candidates) > 0
    assert batch.model_receipt.splink_version == ENTITY_RESOLUTION_SPLINK_VERSION
    assert batch.model_receipt.calibration_status == "bootstrap_unvalidated"
    assert all(candidate.review_status == "review_required" for candidate in batch.candidates)
    assert all(candidate.promotion_status == "not_promoted" for candidate in batch.candidates)
    assert all(candidate.auto_usable is False for candidate in batch.candidates)
    exact = [item for item in batch.candidates if item.identifier_signal == "exact_agreement"]
    conflicts = [item for item in batch.candidates if item.identifier_signal == "conflict"]
    cross_scheme = [item for item in batch.candidates if item.identifier_signal == "not_comparable"]
    assert exact
    assert conflicts
    assert cross_scheme
    assert all(item.candidate_status == "blocked_identifier_conflict" for item in conflicts)
    assert all(item.decision_constraint == "exact_identifier_conflict" for item in conflicts)

    serialized = json.dumps(batch.candidate_rows(), sort_keys=True)
    for literal in (
        "900111222",
        "900333444",
        "provider-77",
        "Acme Colombia",
        "ACME COLOMBIA",
        "company-a",
        "buyer-a",
    ):
        assert literal not in serialized


def test_entity_resolution_is_deterministic_under_input_reordering() -> None:
    observations = [
        observation("source-a", "a", "Comercializadora Andina SAS", identifier="901111111"),
        observation("source-b", "b", "Comercializadora Andina", identifier="901111111"),
        observation("source-c", "c", "Comercializadora Andina Ltda", identifier="901222222"),
    ]
    first = resolve_entity_match_candidates(observations, token_key=KEY)
    second = resolve_entity_match_candidates(reversed(observations), token_key=KEY)
    assert first.result_hash == second.result_hash
    assert first.candidate_rows() == second.candidate_rows()


def test_single_observation_produces_a_versioned_empty_snapshot_receipt() -> None:
    batch = resolve_entity_match_candidates(
        [observation("source-a", "a", "Empresa Solitaria SAS", identifier="901111111")],
        token_key=KEY,
    )
    assert batch.observation_count == 1
    assert batch.comparison_count == 0
    assert batch.candidates == ()
    assert batch.result_hash


def test_blocking_analysis_fails_closed_before_unbounded_pair_generation() -> None:
    observations = [
        observation(f"source-{index}", str(index), "Empresa Repetida SAS", identifier=str(index))
        for index in range(5)
    ]
    with pytest.raises(ContractViolation) as captured:
        resolve_entity_match_candidates(observations, token_key=KEY, max_comparisons=2)
    assert captured.value.to_error_detail().code == ("ENTITY_RESOLUTION_COMPARISON_LIMIT_EXCEEDED")


def test_observation_policy_and_legal_suffix_normalization_are_fail_closed() -> None:
    assert normalize_legal_entity_name("Ácme Colombia S.A.S.") == "acme colombia"
    invalid = observation("source", "record", "Empresa SAS", identifier="900111222")
    with pytest.raises(ContractViolation) as captured:
        resolve_entity_match_candidates(
            [replace(invalid, access_class="RESTRICTED")],  # type: ignore[arg-type]
            token_key=KEY,
        )
    assert captured.value.to_error_detail().code == "ENTITY_RESOLUTION_ACCESS_FORBIDDEN"
    with pytest.raises(ContractViolation) as captured:
        resolve_entity_match_candidates(
            [replace(invalid, identifier_scheme=None)],
            token_key=KEY,
        )
    assert captured.value.to_error_detail().code == "ENTITY_RESOLUTION_IDENTIFIER_INCOMPLETE"
