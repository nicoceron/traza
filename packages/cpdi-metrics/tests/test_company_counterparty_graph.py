from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest

from cpdi_contracts import ContractViolation
from cpdi_metrics.company_counterparty import (
    SECOP_CONTRACT_DATASET_ID,
    SECOP_PROVIDER_BRIDGE_DATASET_ID,
    SOURCE_PROCUREMENT_RELATIONSHIP,
    build_company_counterparty_graph,
    build_exact_nit_provider_bridge,
    normalize_company_nit,
)

KEY = b"company-counterparty-test-key-32bytes"
OBSERVED = {
    "revision-profile": datetime(2026, 8, 27, tzinfo=UTC),
    "revision-provider": datetime(2026, 8, 28, tzinfo=UTC),
    "revision-contract": datetime(2026, 8, 29, tzinfo=UTC),
}


def _profile(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "source_dataset_id": "6cat-2gcs",
        "source_row_id": "profile-1",
        "company_id": "900111222",
        "company_name": "Acme Colombia SAS",
        "department": "ANTIOQUIA",
        "city": "MEDELLIN",
        "ciiu": "6201",
        "macrosector": "SERVICIOS",
        "financial_year": 2024,
        "operating_revenue": 1000.0,
        "profit_loss": 100.0,
        "total_assets": 2000.0,
        "total_liabilities": 800.0,
        "total_equity": 1200.0,
        "source_asset_id": "socrata-6cat-2gcs",
        "source_revision_id": "revision-profile",
        "evidence_id": "evidence-profile",
        "quality_state": "pass",
        "coverage_state": "bounded_observed_year_partitions",
    }
    row.update(overrides)
    return row


def _provider_registry(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "source_dataset_id": SECOP_PROVIDER_BRIDGE_DATASET_ID,
        "source_row_id": "provider-1",
        "organization_id": "900.111.222",
        "organization_name": "Acme Colombia SAS",
        "counterparty_id": "PROV-77",
        "counterparty_name": "Acme Colombia SAS",
        "event_date": date(2023, 6, 1),
        "source_asset_id": "socrata-qmzu-gj57",
        "source_revision_id": "revision-provider",
        "evidence_id": "evidence-provider",
        "quality_state": "pass",
        "coverage_state": "bounded_exact_identifier_lookup",
    }
    row.update(overrides)
    return row


def _procurement(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "source_dataset_id": SECOP_CONTRACT_DATASET_ID,
        "source_row_id": "contract-1",
        "organization_id": "899999999",
        "organization_name": "Public Buyer",
        "counterparty_id": "PROV-77",
        "counterparty_name": "Acme Colombia SAS",
        "geography_code": "ANTIOQUIA",
        "geography_name": "MEDELLIN",
        "event_date": date(2026, 4, 2),
        "measure_value": 1000.0,
        "measure_unit": "source_currency_unspecified",
        "measure_semantics": "source_monetary_value",
        "status": "Activo",
        "source_asset_id": "socrata-jbjy-vk9h",
        "source_revision_id": "revision-contract",
        "evidence_id": "evidence-contract",
        "quality_state": "pass",
        "coverage_state": "bounded_recent_activation",
    }
    row.update(overrides)
    return row


def _receipts() -> tuple[dict[str, object], ...]:
    return (
        {
            "dataset_id": "6cat-2gcs",
            "revision_id": "revision-profile",
            "evidence_id": "evidence-profile",
            "coverage_state": "bounded_observed_year_partitions",
            "full_coverage_claimed": False,
            "row_count": 1,
        },
        {
            "dataset_id": SECOP_PROVIDER_BRIDGE_DATASET_ID,
            "revision_id": "revision-provider",
            "evidence_id": "evidence-provider",
            "coverage_state": "bounded_exact_identifier_lookup",
            "full_coverage_claimed": False,
            "row_count": 1,
        },
        {
            "dataset_id": SECOP_CONTRACT_DATASET_ID,
            "revision_id": "revision-contract",
            "evidence_id": "evidence-contract",
            "coverage_state": "bounded_recent_activation",
            "full_coverage_claimed": False,
            "row_count": 1,
        },
    )


def test_exact_nit_provider_bridge_creates_evidence_backed_relation_without_name_merge() -> None:
    graph = build_company_counterparty_graph(
        [_profile()],
        [_provider_registry()],
        [_procurement()],
        company_nit="900111222",
        observed_by_revision=OBSERVED,
        identifier_key=KEY,
        source_receipts=_receipts(),
    )

    assert len(graph.bridges) == 1
    assert graph.bridges[0].company_nit == "900111222"
    assert graph.bridges[0].provider_code == "PROV-77"
    assert len(graph.projection.records) == 2
    assert len(graph.projection.relationships) == 1
    relation = graph.projection.relationships[0]
    assert relation.relationship_type == SOURCE_PROCUREMENT_RELATIONSHIP
    assert relation.source_entity_id != relation.target_entity_id
    assert {item.source_revision_id for item in relation.evidence} == {
        "revision-contract",
        "revision-provider",
    }
    assert {item.object_id for item in relation.evidence} == {
        "jbjy-vk9h:contract-1",
        "qmzu-gj57:provider-1",
    }
    assert graph.projection.relationship_rows()[0]["source_asset_ids"] == [
        "socrata-jbjy-vk9h",
        "socrata-qmzu-gj57",
    ]
    assert all(signal.review_status == "review_required" for signal in graph.pattern_signals)
    assert {signal.signal_type for signal in graph.pattern_signals} == {"bounded_source_coverage"}

    safe = json.dumps(
        {
            "entities": graph.projection.entity_rows(),
            "relationships": graph.projection.relationship_rows(),
            "bridges": graph.safe_bridge_rows(identifier_key=KEY),
            "candidates": graph.candidates.candidate_rows(),
            "signals": graph.safe_signal_rows(),
            "receipt": graph.receipt.to_dict(),
        },
        default=str,
        sort_keys=True,
    )
    assert "900111222" not in safe
    assert "PROV-77" not in safe
    assert graph.receipt.name_only_auto_merge is False
    assert graph.receipt.candidate_auto_usable is False


def test_graph_receipts_are_deterministic_under_input_reordering() -> None:
    first = build_company_counterparty_graph(
        [_profile()],
        [_provider_registry()],
        [_procurement()],
        company_nit="900111222",
        observed_by_revision=OBSERVED,
        identifier_key=KEY,
        source_receipts=_receipts(),
    )
    second = build_company_counterparty_graph(
        [_profile(source_row_id="profile-2", evidence_id="evidence-profile-2"), _profile()],
        [_provider_registry()],
        [_procurement()],
        company_nit="900111222",
        observed_by_revision=OBSERVED,
        identifier_key=KEY,
        source_receipts=_receipts(),
    )

    assert first.receipt.receipt_hash != second.receipt.receipt_hash
    reordered = build_company_counterparty_graph(
        [_profile()],
        list(reversed([_provider_registry()])),
        list(reversed([_procurement()])),
        company_nit="900111222",
        observed_by_revision=OBSERVED,
        identifier_key=KEY,
        source_receipts=_receipts(),
    )
    assert first.receipt.receipt_hash == reordered.receipt.receipt_hash
    assert first.projection.projection_hash == reordered.projection.projection_hash


def test_same_nit_name_variation_is_a_review_signal_not_a_new_merge() -> None:
    graph = build_company_counterparty_graph(
        [
            _profile(),
            _profile(
                source_row_id="profile-2",
                evidence_id="evidence-profile-2",
                company_name="Acme Colombia Ltda",
            ),
        ],
        [_provider_registry()],
        [_procurement()],
        company_nit="900111222",
        observed_by_revision=OBSERVED,
        identifier_key=KEY,
        source_receipts=_receipts(),
    )

    assert len(graph.projection.records) == 2
    variation = [
        signal
        for signal in graph.pattern_signals
        if signal.signal_type == "identifier_name_variation"
    ]
    assert len(variation) == 1
    assert variation[0].review_status == "review_required"


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        (
            {"counterparty_id": None, "counterparty_name": "Provider only by name"},
            "COMPANY_COUNTERPARTY_COUNTERPARTY_ID_REQUIRED",
        ),
        (
            {"source_dataset_id": "p6dx-8zbt"},
            "COMPANY_COUNTERPARTY_BRIDGE_DATASET_NOT_ALLOWLISTED",
        ),
        (
            {"counterparty_id": "bad code with spaces"},
            "COMPANY_COUNTERPARTY_PROVIDER_CODE_INVALID",
        ),
    ],
)
def test_bridge_rejects_unbounded_or_name_only_relationships(
    overrides: dict[str, object], code: str
) -> None:
    with pytest.raises(ContractViolation) as captured:
        build_exact_nit_provider_bridge(
            [_provider_registry(**overrides)],
            company_nit="900111222",
        )
    assert captured.value.to_error_detail().code == code


def test_personal_columns_fail_closed_before_graph_projection() -> None:
    with pytest.raises(ContractViolation) as captured:
        build_company_counterparty_graph(
            [_profile(supervisor="redacted")],
            [_provider_registry()],
            [_procurement()],
            company_nit="900111222",
            observed_by_revision=OBSERVED,
            identifier_key=KEY,
        )
    assert captured.value.to_error_detail().code == "COMPANY_COUNTERPARTY_PERSONAL_FIELD"


def test_provider_code_reassignment_across_nits_fails_closed() -> None:
    colliding_row = _provider_registry(
        source_row_id="provider-other-nit",
        organization_id="901333444",
        organization_name="Other Company SAS",
        counterparty_name="Other Company SAS",
        event_date=date(2027, 6, 1),
    )

    with pytest.raises(ContractViolation) as captured:
        build_company_counterparty_graph(
            [_profile()],
            [_provider_registry(), colliding_row],
            [_procurement()],
            company_nit="900111222",
            observed_by_revision=OBSERVED,
            identifier_key=KEY,
            source_receipts=_receipts(),
        )

    assert captured.value.to_error_detail().code == "COMPANY_COUNTERPARTY_PROVIDER_CODE_COLLISION"


def test_provider_code_history_uses_latest_bridge_on_or_before_contract_date() -> None:
    observed = {
        **OBSERVED,
        "revision-provider-old": datetime(2026, 8, 28, tzinfo=UTC),
        "revision-provider-future": datetime(2026, 8, 28, tzinfo=UTC),
    }
    graph = build_company_counterparty_graph(
        [_profile()],
        [
            _provider_registry(
                source_row_id="provider-old",
                source_revision_id="revision-provider-old",
                evidence_id="evidence-provider-old",
                event_date=date(2023, 6, 1),
            ),
            _provider_registry(
                source_row_id="provider-future",
                source_revision_id="revision-provider-future",
                evidence_id="evidence-provider-future",
                source_asset_id="asset-provider-future",
                event_date=date(2027, 6, 1),
            ),
        ],
        [_procurement(event_date=date(2026, 4, 2))],
        company_nit="900111222",
        observed_by_revision=observed,
        identifier_key=KEY,
    )

    assert len(graph.projection.relationships) == 1
    relation = graph.projection.relationships[0]
    assert {item.source_revision_id for item in relation.evidence} == {
        "revision-contract",
        "revision-provider-old",
    }
    assert "revision-provider-future" not in {item.source_revision_id for item in relation.evidence}
    assert "qmzu-gj57:provider-old" in graph.projection.relationship_rows()[0]["evidence"]
    assert "provider-future" not in graph.projection.relationship_rows()[0]["evidence"]


def test_contract_before_first_bridge_observation_has_no_relationship() -> None:
    graph = build_company_counterparty_graph(
        [_profile()],
        [_provider_registry(event_date=date(2023, 6, 1))],
        [_procurement(event_date=date(2022, 6, 1))],
        company_nit="900111222",
        observed_by_revision=OBSERVED,
        identifier_key=KEY,
    )

    assert graph.projection.relationships == ()


@pytest.mark.parametrize(
    "event_date",
    [
        "2026-04-02junk",
        "2026-04-02T12:00:00junk",
        "2026-04-02 12:00:00",
        "2026-4-2",
    ],
)
def test_event_date_requires_a_complete_iso_date_or_datetime(event_date: str) -> None:
    with pytest.raises(ContractViolation) as captured:
        build_company_counterparty_graph(
            [_profile()],
            [_provider_registry()],
            [_procurement(event_date=event_date)],
            company_nit="900111222",
            observed_by_revision=OBSERVED,
            identifier_key=KEY,
        )

    assert captured.value.to_error_detail().code == "COMPANY_COUNTERPARTY_DATE_INVALID"


def test_nit_normalization_rejects_leading_zero_forms_instead_of_equating_them() -> None:
    assert normalize_company_nit("900.111.222") == "900111222"
    for value in ("0900111222", "090.011.1222"):
        with pytest.raises(ContractViolation) as captured:
            normalize_company_nit(value)
        assert (
            captured.value.to_error_detail().code == "COMPANY_COUNTERPARTY_LEADING_ZERO_AMBIGUOUS"
        )


def test_relationship_id_survives_refreshed_source_evidence() -> None:
    first = build_company_counterparty_graph(
        [_profile()],
        [_provider_registry()],
        [_procurement()],
        company_nit="900111222",
        observed_by_revision=OBSERVED,
        identifier_key=KEY,
    )
    refreshed = build_company_counterparty_graph(
        [
            _profile(
                source_asset_id="asset-profile-refresh",
                source_revision_id="revision-profile-refresh",
                evidence_id="evidence-profile-refresh",
            )
        ],
        [
            _provider_registry(
                source_asset_id="asset-provider-refresh",
                source_revision_id="revision-provider-refresh",
                evidence_id="evidence-provider-refresh",
            )
        ],
        [
            _procurement(
                source_asset_id="asset-contract-refresh",
                source_revision_id="revision-contract-refresh",
                evidence_id="evidence-contract-refresh",
            )
        ],
        company_nit="900111222",
        observed_by_revision={
            "revision-profile-refresh": OBSERVED["revision-profile"],
            "revision-provider-refresh": OBSERVED["revision-provider"],
            "revision-contract-refresh": OBSERVED["revision-contract"],
        },
        identifier_key=KEY,
    )

    assert first.projection.relationships[0].relationship_id == (
        refreshed.projection.relationships[0].relationship_id
    )
    assert {item.source_revision_id for item in first.projection.relationships[0].evidence} != {
        item.source_revision_id for item in refreshed.projection.relationships[0].evidence
    }
