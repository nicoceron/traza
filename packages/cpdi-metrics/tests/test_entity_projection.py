from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from cpdi_contracts import (
    ContractViolation,
    CursorPageRequest,
    EntityRelationshipQuery,
    EntitySearchRequest,
    ReadContext,
)
from cpdi_metrics import (
    EntityAssertion,
    RelationshipAssertion,
    SourceEntityFact,
    project_entity_graph,
)
from cpdi_metrics.entity_projection import RelationshipSourceEvidence

KEY = b"production-entity-index-key-32b"
NOW = datetime(2026, 8, 27, tzinfo=UTC)


def assertion(
    *,
    nit: str = "900123456",
    name: str = "ACME Colombia S.A.S.",
    revision: str = "revision-rues-1",
    evidence: str = "evidence-rues-1",
    source: str = "rues-public-lookup",
) -> EntityAssertion:
    return EntityAssertion(
        source_system_id=source,
        source_asset_id=f"asset-{source}",
        source_revision_id=revision,
        evidence_id=evidence,
        evidence_label="Public legal-entity source revision",
        entity_type="legal_entity",
        identifier_scheme="NIT",
        identifier_value=nit,
        preferred_name=name,
        alternate_names=(name.replace(" S.A.S.", ""),),
        observed_at=NOW,
        status="active",
        facts=(SourceEntityFact("registration_status", "ACTIVE"),),
        review_status="source_asserted",
    )


def context() -> ReadContext:
    return ReadContext(trace_id="entity-projection-test", purpose_code="compliance")


def test_exact_identifier_merges_sources_without_retaining_plain_identifier() -> None:
    projection = project_entity_graph(
        [
            assertion(),
            assertion(
                name="ACME COLOMBIA SAS",
                revision="revision-supersoc-1",
                evidence="evidence-supersoc-1",
                source="supersociedades-open-data",
            ),
        ],
        [],
        identifier_key=KEY,
    )
    assert len(projection.records) == 1
    detail = projection.records[0].detail
    assert {item.source_revision_id for item in detail.evidence} == {
        "revision-rues-1",
        "revision-supersoc-1",
    }
    assert detail.identifiers[0].value_masked == "***3456"
    assert "900123456" not in detail.model_dump_json()
    rows = projection.entity_rows()
    assert rows[0]["review_status"] == "source_asserted"
    assert rows[0]["status"] == "under_review"
    assert rows[0]["warnings"] == ["SOURCE_ASSERTED_UNREVIEWED"]
    assert "900123456" not in canonical_rows(rows)


def test_similar_names_with_different_identifiers_are_not_merged() -> None:
    projection = project_entity_graph(
        [assertion(), assertion(nit="900123457", revision="revision-rues-2", evidence="e2")],
        [],
        identifier_key=KEY,
    )
    assert len(projection.records) == 2
    assert len({item.detail.entity_id for item in projection.records}) == 2


def test_exact_identifier_relationship_is_visible_with_evidence() -> None:
    public_body = EntityAssertion(
        source_system_id="secop",
        source_asset_id="asset-buyer",
        source_revision_id="revision-buyer",
        evidence_id="evidence-buyer",
        evidence_label="SECOP buyer identity",
        entity_type="public_body",
        identifier_scheme="NIT",
        identifier_value="899999001",
        preferred_name="Entidad Pública",
        observed_at=NOW,
    )
    relation = RelationshipAssertion(
        source_scheme="NIT",
        source_value="900123456",
        target_scheme="NIT",
        target_value="899999001",
        relationship_type="contracted_with",
        source_asset_id="asset-contract",
        source_revision_id="revision-contract",
        evidence_id="evidence-contract",
        evidence_label="SECOP awarded contract",
        valid_from=date(2026, 1, 1),
        valid_to=date(2026, 12, 31),
        confidence=1.0,
    )
    projection = project_entity_graph([assertion(), public_body], [relation], identifier_key=KEY)
    service = projection.read_service(identifier_key=KEY)
    company = service.search(
        EntitySearchRequest(query="900123456", identifier_scheme="NIT"),
        CursorPageRequest(),
        context(),
    ).items[0]
    relationships = service.relationships(
        company.entity_id,
        EntityRelationshipQuery(as_of=date(2026, 6, 1)),
        CursorPageRequest(),
        context(),
    )
    assert relationships.items[0].relationship_type == "CONTRACTED_WITH"
    assert relationships.items[0].evidence[0].source_revision_id == "revision-contract"
    row = projection.relationship_rows()[0]
    assert row["source_asset_ids"] == ["asset-contract"]
    assert "revision-contract" in row["evidence"]


def test_relationship_id_is_stable_when_source_evidence_is_refreshed() -> None:
    public_body = EntityAssertion(
        source_system_id="secop",
        source_asset_id="asset-buyer",
        source_revision_id="revision-buyer",
        evidence_id="evidence-buyer",
        evidence_label="SECOP buyer identity",
        entity_type="public_body",
        identifier_scheme="NIT",
        identifier_value="899999001",
        preferred_name="Entidad Pública",
        observed_at=NOW,
    )
    first = RelationshipAssertion(
        source_scheme="NIT",
        source_value="900123456",
        target_scheme="NIT",
        target_value="899999001",
        relationship_type="contracted_with",
        source_asset_id="asset-contract",
        source_revision_id="revision-contract",
        evidence_id="evidence-contract",
        evidence_label="SECOP exact contract row",
        valid_from=date(2026, 1, 1),
        relationship_key="jbjy-vk9h:contract-1",
        supporting_evidence=(
            RelationshipSourceEvidence(
                source_dataset_id="qmzu-gj57",
                source_asset_id="asset-provider",
                source_revision_id="revision-provider",
                source_row_id="provider-1",
                evidence_id="evidence-provider",
                evidence_label="SECOP exact bridge row",
            ),
            RelationshipSourceEvidence(
                source_dataset_id="jbjy-vk9h",
                source_asset_id="asset-contract",
                source_revision_id="revision-contract",
                source_row_id="contract-1",
                evidence_id="evidence-contract",
                evidence_label="SECOP exact contract row",
            ),
        ),
    )
    refreshed = replace(
        first,
        source_asset_id="asset-contract-refresh",
        source_revision_id="revision-contract-refresh",
        evidence_id="evidence-contract-refresh",
        supporting_evidence=(
            RelationshipSourceEvidence(
                source_dataset_id="qmzu-gj57",
                source_asset_id="asset-provider-refresh",
                source_revision_id="revision-provider-refresh",
                source_row_id="provider-1",
                evidence_id="evidence-provider-refresh",
                evidence_label="SECOP exact bridge row",
            ),
            RelationshipSourceEvidence(
                source_dataset_id="jbjy-vk9h",
                source_asset_id="asset-contract-refresh",
                source_revision_id="revision-contract-refresh",
                source_row_id="contract-1",
                evidence_id="evidence-contract-refresh",
                evidence_label="SECOP exact contract row",
            ),
        ),
    )

    first_projection = project_entity_graph([assertion(), public_body], [first], identifier_key=KEY)
    refreshed_projection = project_entity_graph(
        [assertion(), public_body], [refreshed], identifier_key=KEY
    )

    first_relationship = first_projection.relationships[0]
    refreshed_relationship = refreshed_projection.relationships[0]
    assert first_relationship.relationship_id == refreshed_relationship.relationship_id
    assert {item.source_revision_id for item in first_relationship.evidence} == {
        "revision-contract",
        "revision-provider",
    }
    assert {item.source_revision_id for item in refreshed_relationship.evidence} == {
        "revision-contract-refresh",
        "revision-provider-refresh",
    }
    assert first_projection.relationship_rows()[0]["source_asset_ids"] == [
        "asset-contract",
        "asset-provider",
    ]
    assert refreshed_projection.relationship_rows()[0]["source_asset_ids"] == [
        "asset-contract-refresh",
        "asset-provider-refresh",
    ]
    safe = canonical_rows(refreshed_projection.relationship_rows())
    assert "900123456" not in safe
    assert "899999001" not in safe


def test_proposed_identifier_and_name_only_relationship_fail_closed() -> None:
    with pytest.raises(ContractViolation, match="reviewed or source-asserted"):
        project_entity_graph(
            [replace(assertion(), review_status="proposed")],
            [],
            identifier_key=KEY,
        )

    with pytest.raises(ContractViolation, match="exact reviewed identifier"):
        project_entity_graph(
            [assertion()],
            [
                RelationshipAssertion(
                    source_scheme="NIT",
                    source_value="900123456",
                    target_scheme="NAME",
                    target_value="Similar Company",
                    relationship_type="possibly_related_to",
                    source_asset_id="asset-name-match",
                    source_revision_id="revision-name-match",
                    evidence_id="evidence-name-match",
                    evidence_label="Name similarity only",
                )
            ],
            identifier_key=KEY,
        )


def test_personal_facts_and_natural_people_are_rejected() -> None:
    with pytest.raises(ContractViolation, match="Personal or contact"):
        project_entity_graph(
            [
                replace(
                    assertion(),
                    facts=(SourceEntityFact("contact_email", "redacted@example.invalid"),),
                )
            ],
            [],
            identifier_key=KEY,
        )
    with pytest.raises(ContractViolation, match="Natural-person"):
        project_entity_graph(
            [replace(assertion(), entity_type="person")],
            [],
            identifier_key=KEY,
        )


def test_projection_hash_is_deterministic() -> None:
    first = project_entity_graph([assertion()], [], identifier_key=KEY)
    second = project_entity_graph([assertion()], [], identifier_key=KEY)
    assert first.projection_hash == second.projection_hash
    assert len(first.projection_hash) == 64


def canonical_rows(rows: object) -> str:
    """Stable test-only representation used to detect identifier leakage."""

    import json

    return json.dumps(rows, default=str, sort_keys=True)


def test_reviewed_entity_is_approved_and_preserves_asserted_status() -> None:
    projection = project_entity_graph(
        [replace(assertion(), review_status="reviewed")], [], identifier_key=KEY
    )
    row = projection.entity_rows()[0]
    assert row["review_status"] == "approved"
    assert row["status"] == "active"
    assert row["warnings"] == []
