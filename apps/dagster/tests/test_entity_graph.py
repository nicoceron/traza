"""Exact-identifier and privacy proofs for the P21 public entity projection."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest

from cpdi_contracts import ContractViolation
from cpdi_orchestration.entity_graph import project_public_entity_graph

KEY = b"p21-public-entity-projection-key"
OBSERVED = {
    "revision-company-a": datetime(2026, 8, 25, tzinfo=UTC),
    "revision-company-b": datetime(2026, 8, 26, tzinfo=UTC),
    "revision-secop": datetime(2026, 8, 27, tzinfo=UTC),
}


def _company(
    company_id: str,
    revision_id: str,
    evidence_id: str,
    *,
    name: str = "Empresa Repetida SAS",
    quality: str = "pass",
) -> dict[str, object]:
    return {
        "source_dataset_id": "6cat-2gcs",
        "source_row_id": evidence_id,
        "company_id": company_id,
        "company_name": name,
        "department": "ANTIOQUIA",
        "city": "MEDELLIN",
        "ciiu": "6201",
        "macrosector": "SERVICIOS",
        "financial_year": 2024,
        "operating_revenue": 1000.0,
        "profit_loss": 100.0,
        "total_assets": 1200.0,
        "total_liabilities": 500.0,
        "total_equity": 700.0,
        "source_asset_id": f"asset-{revision_id}",
        "source_revision_id": revision_id,
        "evidence_id": evidence_id,
        "quality_state": quality,
    }


def _procurement(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "source_dataset_id": "p6dx-8zbt",
        "source_row_id": "secop-row-1",
        "organization_id": "900111222",
        "organization_name": "Empresa Repetida SAS",
        "counterparty_id": "900333444",
        "counterparty_name": "Empresa Repetida SAS",
        "event_date": datetime(2026, 4, 2, 17, 30, tzinfo=UTC),
        "source_asset_id": "asset-secop",
        "source_revision_id": "revision-secop",
        "evidence_id": "evidence-secop",
        "quality_state": "warning",
    }
    row.update(overrides)
    return row


def test_projection_connects_exact_nits_without_name_only_merges_or_literals() -> None:
    projection = project_public_entity_graph(
        [
            _company("900111222", "revision-company-a", "evidence-company-a"),
            _company("900333444", "revision-company-b", "evidence-company-b"),
            _company(
                "900555666",
                "revision-company-b",
                "evidence-pending",
                quality="pending_review",
            ),
        ],
        [_procurement()],
        observed_by_revision=OBSERVED,
        identifier_key=KEY,
    )
    assert len(projection.records) == 2
    assert len(projection.relationships) == 1
    assert len({record.detail.entity_id for record in projection.records}) == 2
    relationship = projection.relationships[0]
    assert relationship.relationship_type == "SOURCE_PROCUREMENT_COUNTERPARTY"
    assert relationship.valid_from == date(2026, 4, 2)
    assert relationship.source_entity_id != relationship.target_entity_id
    serialized = json.dumps(
        {
            "entities": projection.entity_rows(),
            "relationships": projection.relationship_rows(),
        },
        default=str,
        sort_keys=True,
    )
    for literal in ("900111222", "900333444", "900555666"):
        assert literal not in serialized
    assert set(
        revision for row in projection.entity_rows() for revision in row["source_revision_ids"]
    ) == set(OBSERVED)
    assert projection.relationship_rows()[0]["source_revision_ids"] == ["revision-secop"]


def test_projection_is_deterministic_under_input_reordering() -> None:
    companies = [
        _company("900111222", "revision-company-a", "evidence-company-a"),
        _company("900333444", "revision-company-b", "evidence-company-b"),
    ]
    first = project_public_entity_graph(
        companies,
        [_procurement()],
        observed_by_revision=OBSERVED,
        identifier_key=KEY,
    )
    second = project_public_entity_graph(
        list(reversed(companies)),
        [_procurement()],
        observed_by_revision=OBSERVED,
        identifier_key=KEY,
    )
    assert first.projection_hash == second.projection_hash
    assert first.entity_rows() == second.entity_rows()
    assert first.relationship_rows() == second.relationship_rows()


def test_incomplete_or_unregistered_counterparty_fails_closed() -> None:
    company = _company("900111222", "revision-company-a", "evidence-company-a")
    with pytest.raises(ContractViolation, match="incomplete or semantically unregistered"):
        project_public_entity_graph(
            [company],
            [_procurement(counterparty_name=None)],
            observed_by_revision=OBSERVED,
            identifier_key=KEY,
        )
    with pytest.raises(ContractViolation, match="semantics are not registered"):
        project_public_entity_graph(
            [company],
            [_procurement(source_dataset_id="unknown-dataset")],
            observed_by_revision=OBSERVED,
            identifier_key=KEY,
        )
