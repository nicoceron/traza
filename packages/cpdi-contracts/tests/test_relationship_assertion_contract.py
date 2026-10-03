"""Finite human assertions reject invented endpoint kinds and preserve old work bytes."""

import pytest
from pydantic import ValidationError

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.relationship_assertions import RecordRelationship, RelationshipTerms
from cpdi_contracts.workflows import WorkContent


def terms():
    return {
        "source": {
            "kind": "directory",
            "evidence_id": "observed-company",
            "evidence_sha256": "a" * 64,
        },
        "target": {
            "kind": "document",
            "entity_kind": "site",
            "citation": {
                "kind": "document_extraction",
                "document_id": "document-one",
                "document_revision": 3,
                "document_sha256": "b" * 64,
                "extraction_id": "extraction-one",
                "extraction_revision": 2,
                "extraction_sha256": "c" * 64,
            },
        },
        "relation": "operates_at",
        "as_of": "2026-10-02",
        "valid_from": None,
        "valid_to": None,
    }


@pytest.mark.parametrize(
    "fault",
    [
        "person",
        "ownership",
        "reversed",
        "same_endpoint",
        "wrong_target",
        "public_url",
        "automatic_dates",
    ],
)
def test_closed_relation_endpoint_and_date_meaning(fault):
    raw = terms()
    if fault == "person":
        raw["target"]["entity_kind"] = "person"
    elif fault == "ownership":
        raw["relation"] = "owns"
    elif fault == "reversed":
        raw.update(valid_from="2027-01-01", valid_to="2026-01-01")
    elif fault == "same_endpoint":
        raw["source"] = {**raw["target"], "entity_kind": "company"}
    elif fault == "wrong_target":
        raw["relation"] = "supplies_to"
    elif fault == "public_url":
        raw["target"] = {"kind": "url", "url": "https://example.test/site"}
    else:
        raw["date_basis"] = "source_verified"
    with pytest.raises(ValidationError):
        RelationshipTerms.model_validate(raw)


def test_empty_boundaries_are_unknown_and_exact_citations_are_finite_unique():
    raw = terms()
    assert RelationshipTerms.model_validate(raw).valid_to is None
    body = dict(
        expected_revision=1,
        expected_sha256="a" * 64,
        assertion_id="one",
        terms=raw,
        citations=[raw["target"]["citation"]],
        rationale="Private human assertion only.",
    )
    assert len(RecordRelationship.model_validate(body).citations) == 1
    for citations in ([], body["citations"] * 2, body["citations"] * 5):
        with pytest.raises(ValidationError):
            RecordRelationship.model_validate({**body, "citations": citations})


def test_legacy_absent_field_hash_stays_identical():
    content = WorkContent(
        owner="actor",
        scope={"question": "Private test question", "geography": "National", "as_of": "2026-10-02"},
    )
    old = content.model_dump(mode="json")
    assert "relationship_assertions" not in old
    assert WorkContent.model_validate(old).model_dump(mode="json") == old
    assert canonical_json_hash(content) == canonical_json_hash(old)
