"""Isolated P15 exact procurement join; synthetic, clearly labeled rows only."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from cpdi_contracts import ContractViolation
from cpdi_metrics import build_company_counterparty_graph, build_company_procurement_join
from cpdi_metrics.company_counterparty import (
    COMPANY_COUNTERPARTY_MODEL_VERSION,
    COMPANY_PROCUREMENT_JOIN_ID,
    SECOP_CONTRACT_DATASET_ID,
    SECOP_PROVIDER_BRIDGE_DATASET_ID,
)

START, END = date(2025, 1, 1), date(2026, 1, 1)


def _provider(code: str | None, registered: date | None, status: str = "supported") -> dict:
    return {
        "source_row_id": f"row-{code}",
        "provider_code": code,
        "code_status": status,
        "registered_on": registered,
    }


def _row(row_id: str, code: str, signed: date, value: str | None, contract_id=None) -> dict:
    return {
        "source_row_id": row_id,
        "provider_code": code,
        "contract_id": contract_id if contract_id is not None else f"CO1.PCCNTR.{row_id}",
        "buyer_identifier": "899999001",
        "buyer_name": "Synthetic public buyer",
        "signature_date": signed,
        "registered_value": Decimal(value) if value is not None else None,
        "value_status": "present" if value is not None else "missing",
        "source_status": "Activo",
    }


def _group(code: str, rows: list[dict]) -> dict:
    values = [row["registered_value"] for row in rows if row["registered_value"] is not None]
    ids = [row["contract_id"] for row in rows if row["contract_id"]]
    return {
        "provider_code": code,
        "records": len(rows),
        "contract_ids": len(ids),
        "distinct_contract_ids": len(set(ids)),
        "value_count": len(values),
        "value_sum": sum(values, Decimal(0)) if values else None,
    }


def _join(providers, reverse, rows, *, undated=(), truncated=False, groups=None):
    codes = sorted({row["provider_code"] for row in rows})
    return build_company_procurement_join(
        provider_rows=providers,
        reverse_rows=reverse,
        contract_groups=groups
        if groups is not None
        else [_group(code, [r for r in rows if r["provider_code"] == code]) for code in codes],
        undated_groups=list(undated),
        contract_rows=rows,
        contract_rows_truncated=truncated,
        cohort_start=START,
        cohort_end=END,
        max_provider_codes=10,
    )


def _owned(*codes: str) -> list[dict]:
    return [{"provider_code": code, "same_identifier": True} for code in codes]


def _partition_total(result: dict) -> int:
    counts = result["counts"]
    return (
        counts["matched_records"]
        + counts["unmatched"]["contract_signed_before_provider_registration"]
        + sum(counts["unresolved"].values())
    )


def test_exact_bridge_matches_counts_every_record_and_totals_registered_value():
    rows = [
        _row("1001", "70001", date(2025, 2, 10), "1500000.50"),
        _row("1002", "70001", date(2025, 8, 1), "2500000"),
        _row("2001", "70002", date(2025, 3, 1), "100"),
        _row("2002", "70002", date(2025, 7, 15), "900"),
    ]
    result = _join(
        [_provider("70001", date(2020, 3, 1)), _provider("70002", date(2025, 6, 1))],
        _owned("70001", "70002"),
        rows,
        undated=[{"provider_code": "70001", "records": 1}],
    )
    assert result["join_id"] == COMPANY_PROCUREMENT_JOIN_ID
    assert result["outcome"] == "matched_contracts" and result["identity_resolution"] == "exact"
    assert result["counts"]["matched_records"] == 3
    assert result["counts"]["unmatched"] == {
        "contract_signed_before_provider_registration": 1,
        "contract_signature_date_missing": 1,
    }
    assert _partition_total(result) == result["cardinality"]["contract_records_in_cohort"] == 4
    assert result["registered_value"] == {
        "status": "computed",
        "amount": "4000900.5",
        "currency": "COP",
        "contracts": 3,
        "withheld_reasons": [],
    }
    assert [item["classification"] for item in result["contracts"]] == [
        "matched",
        "matched",
        "contract_signed_before_provider_registration",
        "matched",
    ]
    assert [item["account"] for item in result["provider_accounts"]] == [1, 2]
    assert result["cardinality"]["matched_buyers"] == 1
    encoded = json.dumps(result, default=str)
    # Provider codes stay internal; accounts are ordinals within this receipt.
    assert "70001" not in encoded and "70002" not in encoded
    assert result["name_matching_used"] is False and result["revenue_inference"] is False


def test_code_shared_with_another_identifier_stays_unresolved_and_never_totals():
    rows = [_row("1001", "70001", date(2025, 2, 10), "10")]
    shared = _join(
        [_provider("70001", date(2020, 1, 1))],
        [*_owned("70001"), {"provider_code": "70001", "same_identifier": False}],
        rows,
    )
    assert shared["outcome"] == "ambiguous_identity"
    assert shared["identity_resolution"] == "ambiguous"
    assert shared["counts"]["matched_records"] == 0
    assert shared["counts"]["unresolved"]["provider_code_shared_with_another_identifier"] == 1
    assert shared["registered_value"]["status"] == "no_matched_contracts"
    assert shared["registered_value"]["amount"] is None
    assert shared["contracts"][0]["classification"] == (
        "provider_code_shared_with_another_identifier"
    )
    missing_reverse = _join([_provider("70001", date(2020, 1, 1))], [], rows)
    assert missing_reverse["provider_accounts"][0]["resolution"] == (
        "provider_code_reverse_lookup_inconsistent"
    )
    partial = _join(
        [_provider("70001", date(2020, 1, 1)), _provider("70002", date(2020, 1, 1))],
        [*_owned("70001", "70002"), {"provider_code": "70002", "same_identifier": False}],
        [*rows, _row("2001", "70002", date(2025, 4, 1), "99")],
    )
    assert partial["identity_resolution"] == "partially_ambiguous"
    assert partial["outcome"] == "matched_contracts"
    assert partial["registered_value"]["amount"] == "10"
    assert _partition_total(partial) == 2


def test_registration_date_gaps_and_unverifiable_splits_are_not_matched():
    rows = [_row("1001", "70001", date(2025, 2, 10), "10")]
    undated = _join([_provider("70001", None)], _owned("70001"), rows)
    assert undated["counts"]["unresolved"]["provider_registration_date_missing"] == 1
    assert undated["provider_accounts"][0]["registered_on"] is None
    split = _join(
        [_provider("70001", date(2025, 6, 1))],
        _owned("70001"),
        rows,
        truncated=True,
        groups=[{**_group("70001", rows), "records": 1500}],
    )
    assert split["counts"]["unresolved"]["temporal_split_requires_complete_rows"] == 1500
    assert split["counts"]["matched_records"] == 0
    assert split["cardinality"]["rows_complete"] is False
    assert split["cardinality"]["matched_buyers"] is None
    future = _join([_provider("70001", date(2026, 3, 1))], _owned("70001"), rows)
    assert future["outcome"] == "no_matched_contracts_in_cohort"
    assert future["counts"]["unmatched"]["contract_signed_before_provider_registration"] == 1


@pytest.mark.parametrize(
    ("rows", "groups", "truncated", "reason"),
    [
        (
            [_row("1", "70001", date(2025, 2, 1), "5"), _row("2", "70001", date(2025, 3, 1), None)],
            None,
            False,
            "INCOMPLETE_REGISTERED_VALUE",
        ),
        (
            [
                _row("1", "70001", date(2025, 2, 1), "5", contract_id="CO1.PCCNTR.SAME"),
                _row("2", "70001", date(2025, 3, 1), "6", contract_id="CO1.PCCNTR.SAME"),
            ],
            None,
            False,
            "DUPLICATE_CONTRACT_ID",
        ),
        (
            [_row("1", "70001", date(2025, 2, 1), "5", contract_id="")],
            None,
            False,
            "MISSING_CONTRACT_ID",
        ),
        (
            [_row("1", "70001", date(2025, 2, 1), "5")],
            [
                {
                    **_group("70001", [_row("1", "70001", date(2025, 2, 1), "5")]),
                    "value_sum": Decimal("6"),
                }
            ],
            False,
            "AGGREGATE_ROW_VALUE_MISMATCH",
        ),
        (
            [_row("1", "70001", date(2025, 2, 1), "5")],
            [{**_group("70001", [_row("1", "70001", date(2025, 2, 1), "5")]), "records": 2}],
            False,
            "AGGREGATE_ROW_COUNT_MISMATCH",
        ),
        (
            [_row("1", "70001", date(2025, 2, 1), "5")],
            [{**_group("70001", [_row("1", "70001", date(2025, 2, 1), "5")]), "records": 1001}],
            True,
            "PARTITION_EXCEEDS_VERIFIABLE_ROWS",
        ),
    ],
)
def test_registered_value_is_withheld_with_an_exact_reason(rows, groups, truncated, reason):
    for row in rows:
        if row["contract_id"] == "":
            row["contract_id"] = None
    result = _join(
        [_provider("70001", date(2020, 1, 1))],
        _owned("70001"),
        rows,
        truncated=truncated,
        groups=groups,
    )
    value = result["registered_value"]
    assert value["status"] == "withheld" and value["amount"] is None
    assert reason in value["withheld_reasons"]
    assert value["contracts"] == result["counts"]["matched_records"] > 0


def test_no_provider_code_is_explicit_and_never_zero_filled():
    result = _join([_provider(None, None, "missing"), _provider(None, None, "unsupported")], [], [])
    assert result["outcome"] == "no_provider_code"
    assert result["identity_resolution"] == "not_observed"
    assert result["counts"] is None and result["contracts"] == []
    assert result["cardinality"]["contract_records_in_cohort"] is None
    assert result["cardinality"]["provider_rows_without_code"] == 1
    assert result["cardinality"]["provider_rows_unsupported_code"] == 1
    assert result["registered_value"]["status"] == "not_applicable"
    assert result["registered_value"]["amount"] is None


def test_join_inputs_are_revalidated_at_the_p15_boundary():
    rows = [_row("1", "70001", date(2025, 2, 1), "5")]
    for change in (
        {"signature_date": date(2026, 1, 1)},
        {"provider_code": "99"},
        {"value_status": "present", "registered_value": None},
        {"signature_date": datetime(2025, 2, 1, tzinfo=UTC)},
    ):
        with pytest.raises(ContractViolation) as error:
            _join(
                [_provider("70001", date(2020, 1, 1))],
                _owned("70001"),
                [{**rows[0], **change}],
                groups=[_group("70001", rows)],
            )
        assert error.value.to_error_detail().code == "COMPANY_PROCUREMENT_JOIN_INPUT_INVALID"


def _graph_rows(contract_date: date):
    profile = {
        "source_dataset_id": "6cat-2gcs",
        "source_row_id": "profile-1",
        "company_id": "900111222",
        "company_name": "Synthetic Company SAS",
        "source_asset_id": "socrata-6cat-2gcs",
        "source_revision_id": "revision-profile",
        "evidence_id": "evidence-profile",
        "quality_state": "pass",
    }
    provider = {
        "source_dataset_id": SECOP_PROVIDER_BRIDGE_DATASET_ID,
        "source_row_id": "provider-1",
        "organization_id": "900111222",
        "organization_name": "Synthetic Company SAS",
        "counterparty_id": "PROV-77",
        "counterparty_name": "Synthetic Company SAS",
        "event_date": date(2023, 6, 1),
        "source_asset_id": "socrata-qmzu-gj57",
        "source_revision_id": "revision-provider",
        "evidence_id": "evidence-provider",
        "quality_state": "pass",
    }
    contracts = [
        {
            "source_dataset_id": SECOP_CONTRACT_DATASET_ID,
            "source_row_id": f"contract-{index}",
            "organization_id": "899999999",
            "organization_name": "Synthetic public buyer",
            "counterparty_id": "PROV-77",
            "event_date": signed,
            "source_asset_id": "socrata-jbjy-vk9h",
            "source_revision_id": "revision-contract",
            "evidence_id": "evidence-contract",
            "quality_state": "pass",
        }
        for index, signed in enumerate((contract_date, date(2022, 6, 1)))
    ]
    return [profile], [provider], contracts


def test_graph_receipt_counts_unmatched_rows_and_verifies_the_request_period():
    observed = {
        name: datetime(2026, 8, 27, tzinfo=UTC)
        for name in ("revision-profile", "revision-provider", "revision-contract")
    }
    graph = build_company_counterparty_graph(
        *_graph_rows(date(2024, 4, 2)),
        company_nit="900111222",
        observed_by_revision=observed,
        identifier_key=b"company-procurement-test-key-32b",
        procurement_period=(date(2022, 1, 1), date(2024, 12, 31)),
    )
    receipt = graph.receipt.to_dict()
    assert receipt["model_version"] == COMPANY_COUNTERPARTY_MODEL_VERSION == "1.2.0"
    join = receipt["procurement_join"]
    assert join["contract_rows"] == 2 and join["matched_contract_rows"] == 1
    assert join["unmatched_contract_rows"] == {"contract_signed_before_provider_registration": 1}
    assert join["period_verified"] is True and join["period_end_inclusive"] == "2024-12-31"
    assert join["provider_code_collisions"] == "fail_closed"
    assert "900111222" not in json.dumps(receipt) and "PROV-77" not in json.dumps(receipt)
    with pytest.raises(ContractViolation) as error:
        build_company_counterparty_graph(
            *_graph_rows(date(2025, 4, 2)),
            company_nit="900111222",
            observed_by_revision=observed,
            identifier_key=b"company-procurement-test-key-32b",
            procurement_period=(date(2022, 1, 1), date(2024, 12, 31)),
        )
    assert error.value.to_error_detail().code == "COMPANY_COUNTERPARTY_PROCUREMENT_PERIOD_MISMATCH"
