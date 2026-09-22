"""Identity assertions do not grant official or canonical identity semantics."""

import pytest

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.identity_mapping import (
    CreateIdentityMapping,
    RetainedIdentityObservation,
    ReviewIdentityMapping,
)


def observation():
    payload = {
        "candidate_id": "candidate-test",
        "revision_id": "source-test-v1",
        "name": "Isolated test",
        "identifier_scheme": "NIT_CO_BASE",
        "source_ids": ["test-only:source"],
        "evidence_page_sha256": ["e" * 64],
    }
    sha256 = canonical_json_hash(payload)
    return {
        "pointer": {
            "case_id": "case-test",
            "work_revision": 1,
            "work_sha256": "f" * 64,
            "evidence_id": "evidence-test",
            "evidence_sha256": sha256,
        },
        "evidence": {
            "evidence_id": "evidence-test",
            "kind": "directory",
            "source_identity": "candidate-test",
            "source_revision": "source-test-v1",
            "observed_at": "2026-09-22T00:00:00Z",
            "complete": True,
            "payload": payload,
            "sha256": sha256,
        },
    }


@pytest.mark.parametrize(
    "field",
    [
        "candidate_id",
        "revision_id",
        "name",
        "identifier_scheme",
        "source_ids",
        "evidence_page_sha256",
    ],
)
def test_retained_identity_requires_exact_source_provenance(field):
    value = observation()
    assert RetainedIdentityObservation.model_validate(value)
    value["evidence"]["payload"].pop(field)
    digest = canonical_json_hash(value["evidence"]["payload"])
    value["evidence"]["sha256"] = value["pointer"]["evidence_sha256"] = digest
    with pytest.raises(ValueError, match="SOURCE_PROVENANCE_REQUIRED"):
        RetainedIdentityObservation.model_validate(value)


def test_identity_decisions_require_reason_and_cannot_supply_arbitrary_source_payload():
    pointer = observation()["pointer"]
    with pytest.raises(ValueError):
        CreateIdentityMapping(
            subject=pointer, source=pointer, purpose="   ", rationale="Missing purpose"
        )
    with pytest.raises(ValueError):
        ReviewIdentityMapping(
            expected_revision=1,
            expected_sha256="a" * 64,
            decision="accepted",
            rationale="",
            official_verification=True,
        )
    with pytest.raises(ValueError):
        CreateIdentityMapping(
            subject=pointer,
            source=pointer,
            purpose="Test scope",
            rationale="Test rationale",
            evidence=observation()["evidence"],
        )
