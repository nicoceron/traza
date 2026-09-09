"""Synthetic partition regressions; no source rows, identifiers, or PII fixtures."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from releases.native_stack_r1 import (
    source_foundation_semantic_contracts as legacy_hash,
    source_semantics_procurement as compatibility,
)
from releases.native_stack_r1.source_semantics_procurement import (
    CONTRACTS_SOURCE,
    MAX_KEY_GROUPS,
    PROCESSES_SOURCE,
    SCHEMA_PINS,
    export_procurement_contracts,
    schema_fingerprint,
    validate_contract_count,
    validate_procurement_join,
)

from cpdi_contracts import canonical_json_hash as contracts_json_hash
from cpdi_source_socrata import procurement_semantics as installed_procurement


def evidence():
    return {
        "temporal_mode": "as_observed_source_snapshot",
        "partition_complete": True,
        "partition_receipt_sha256": "a" * 64,
        "right_lookup_scope": "all_selected_left_keys_without_time_or_status_filter",
        "left_partition": {
            "period_field": "fecha_de_firma",
            "start": "2026-09-01",
            "end": "2026-09-02",
        },
        "sources": {
            source: {
                **pin,
                "rows_updated_before": 100,
                "rows_updated_after": 100,
                "retrieval_started_at": "2026-09-08T14:00:00+00:00",
                "retrieval_finished_at": "2026-09-08T14:00:02+00:00",
            }
            for source, pin in SCHEMA_PINS.items()
        },
    }


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        0,
        -0.0,
        1.25,
        "Colombia ñ 雪",
        [None, False, 12],
        {"z": {"é": "\n\t\\"}, "a": [1, "001"]},
        {"b": 1, "a": 2},
    ],
)
def test_installed_canonical_hash_has_exact_legacy_byte_parity(value):
    assert installed_procurement.canonical_json_bytes(value) == legacy_hash.canonical_json_bytes(
        value
    )
    assert installed_procurement.canonical_json_hash(value) == legacy_hash.canonical_json_hash(
        value
    )


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
def test_canonical_json_uses_contracts_owner_and_rejects_nonfinite_values(value):
    assert installed_procurement.canonical_json_hash is contracts_json_hash
    for serialize in (
        installed_procurement.canonical_json_bytes,
        installed_procurement.canonical_json_hash,
    ):
        with pytest.raises(ValueError):
            serialize({"value": value})


def test_release_module_is_a_compatibility_reexport():
    for name in compatibility.__all__:
        assert getattr(compatibility, name) is getattr(installed_procurement, name)
    assert validate_procurement_join is installed_procurement.validate_procurement_join
    assert validate_contract_count is installed_procurement.validate_contract_count
    assert export_procurement_contracts is installed_procurement.export_procurement_contracts
    assert schema_fingerprint is installed_procurement.schema_fingerprint


def join(**overrides):
    args = {
        "join_id": "secop2-supplier-account-membership/1",
        "left_source": CONTRACTS_SOURCE,
        "right_source": PROCESSES_SOURCE,
        "left_key": "codigo_proveedor",
        "right_key": "codigoproveedor",
        "left_groups": [
            {"codigo_proveedor": "0001", "records": 4},
            {"codigo_proveedor": "0002", "records": 2},
        ],
        "right_groups": [{"codigoproveedor": "0001", "records": 3}],
        "evidence": evidence(),
    }
    args.update(overrides)
    return validate_procurement_join(**args)


def test_export_is_json_serializable_exact_and_not_global_approval():
    result = export_procurement_contracts()
    assert json.loads(json.dumps(result)) == result
    assert result["whole_resource_semantic_approval"] is False
    assert result["canonical_company_identity"] is False
    assert result["joins"][1]["right"]["field"] == "id_del_portafolio"
    assert result["joins"][1]["status"] == "review_only"
    assert result["joins"][2]["right"]["field"] == "codigoproveedor"
    receipt_ids = {item["id"] for item in result["evidence_receipts"]}
    assert all(set(item["evidence"]) <= receipt_ids for item in result["joins"])
    result["source_schema_pins"].clear()
    assert export_procurement_contracts()["source_schema_pins"]


def test_membership_preserves_left_grain_and_unmatched_not_fanout():
    result = join()
    assert result["accepted"]
    facts = result["facts"]
    assert facts["contract_records"] == 6
    assert facts["matched_contract_records"] == 4
    assert facts["unmatched_contract_records"] == 2
    assert facts["raw_inner_join_records_if_used"] == 12
    assert facts["process_contract_relationship"] is False
    assert "0001" not in json.dumps(result)
    assert "0002" not in json.dumps(result)
    assert result["global_key_uniqueness"] == "not_proven"


def test_many_to_one_allows_left_repetition_but_rejects_right_repetition():
    bad = join(operation="raw_many_to_one")
    assert bad["issue_codes"] == ["RIGHT_KEY_NOT_UNIQUE"]
    good = join(
        operation="raw_many_to_one", right_groups=[{"codigoproveedor": "0001", "records": 1}]
    )
    assert good["accepted"]
    assert good["facts"]["attribute_join_authorized"] is False


def test_exact_text_keys_do_not_normalize_leading_zeros():
    result = join(
        left_groups=[
            {"codigo_proveedor": "0001", "records": 1},
            {"codigo_proveedor": "1", "records": 2},
        ],
        right_groups=[{"codigoproveedor": "1", "records": 1}],
    )
    assert result["accepted"]
    assert result["facts"]["matched_contract_records"] == 2
    assert result["facts"]["unmatched_contract_records"] == 1


@pytest.mark.parametrize(
    ("identifier", "right_key", "error"),
    [
        (
            "secop2-contract-process-id/1",
            "id_del_proceso",
            "PROCESS_IDENTIFIER_NAMESPACE_UNPROVEN",
        ),
        (
            "secop2-contract-portfolio/1",
            "id_del_portafolio",
            "PORTFOLIO_NAMESPACE_BRIDGE_REVIEW_REQUIRED",
        ),
    ],
)
def test_sample_match_and_unique_partition_cannot_approve_process_bridge(
    identifier, right_key, error
):
    result = join(
        join_id=identifier,
        left_key="proceso_de_compra",
        right_key=right_key,
        left_groups=[],
        right_groups=[],
    )
    assert result["issue_codes"] == [error]
    assert result["facts"] is None


@pytest.mark.parametrize(
    "value", [None, "", " ", "No Definido", "0", "000", " 1", "1 ", 1, "\uff11", "1.0"]
)
def test_missing_sentinel_or_coerced_supplier_codes_fail_closed(value):
    result = join(left_groups=[{"codigo_proveedor": value, "records": 1}], right_groups=[])
    assert "UNSUPPORTED_OR_MISSING_PLATFORM_CODE" in result["issue_codes"]
    assert result["facts"] is None


@pytest.mark.parametrize("value", [True, -1, 0, "1", 1.5])
def test_group_counts_are_exact_positive_integers(value):
    assert (
        "INVALID_GROUP_COUNT"
        in join(right_groups=[{"codigoproveedor": "0001", "records": value}])["issue_codes"]
    )


def test_group_shape_bounds_and_unrequested_keys_fail_closed():
    assert (
        "DUPLICATE_GROUP_KEY"
        in join(right_groups=[{"codigoproveedor": "0001", "records": 1}] * 2)["issue_codes"]
    )
    assert (
        "KEY_GROUP_BOUND_EXCEEDED" in join(right_groups=[{}] * (MAX_KEY_GROUPS + 1))["issue_codes"]
    )
    assert (
        "EXACT_GROUP_FIELDS_REQUIRED"
        in join(right_groups=[{"name": "synthetic", "records": 1}])["issue_codes"]
    )
    assert (
        "RIGHT_LOOKUP_CONTAINS_UNREQUESTED_KEYS"
        in join(right_groups=[{"codigoproveedor": "999", "records": 1}])["issue_codes"]
    )


@pytest.mark.parametrize(
    ("key", "value", "error"),
    [
        ("partition_complete", False, "PARTITION_COMPLETENESS_UNPROVEN"),
        ("right_lookup_scope", "same_signature_date", "RIGHT_LOOKUP_COVERAGE_UNPROVEN"),
        ("temporal_mode", "status_at_contract_signature", "TEMPORAL_CONTEXT_UNSUPPORTED"),
        ("partition_receipt_sha256", None, "PARTITION_RECEIPT_REQUIRED"),
    ],
)
def test_evidence_gates(key, value, error):
    context = evidence()
    context[key] = value
    assert error in join(evidence=context)["issue_codes"]


@pytest.mark.parametrize(
    ("key", "value", "error"),
    [
        ("field_types_sha256", "0" * 64, "SOURCE_SCHEMA_MISMATCH"),
        ("view_last_modified", 0, "SOURCE_VIEW_REVISION_MISMATCH"),
        ("rows_updated_after", 101, "SOURCE_DATA_REVISION_UNSTABLE_OR_MISSING"),
        ("rows_updated_before", None, "SOURCE_DATA_REVISION_UNSTABLE_OR_MISSING"),
        ("retrieval_started_at", "2026-09-08", "RETRIEVAL_TIME_REQUIRED"),
        ("retrieval_started_at", "2026-09-09T00:00:00+00:00", "RETRIEVAL_TIME_REVERSED"),
    ],
)
def test_schema_revision_and_temporal_drift(key, value, error):
    context = evidence()
    context["sources"][PROCESSES_SOURCE][key] = value
    assert error in join(evidence=context)["issue_codes"]


def test_wrong_source_nit_name_or_alias_cannot_join():
    assert join(right_source="www.datos.gov.co:qmzu-gj57")["issue_codes"] == [
        "EXACT_SOURCE_PAIR_REQUIRED"
    ]
    assert join(left_key="documento_proveedor", right_key="nit_del_proveedor_adjudicado")[
        "issue_codes"
    ] == ["EXACT_DOCUMENTED_FIELD_PAIR_REQUIRED"]
    assert join(right_key="codigo_proveedor")["issue_codes"] == [
        "EXACT_DOCUMENTED_FIELD_PAIR_REQUIRED"
    ]


def test_missing_partition_evidence_and_unknown_operations_fail_closed():
    assert join(evidence=None)["issue_codes"] == ["PARTITION_EVIDENCE_REQUIRED"]
    assert "PARTITION_EVIDENCE_REQUIRED" in join(evidence={})["issue_codes"]
    assert "JOIN_OPERATION_UNSUPPORTED" in join(operation="canonical_company_merge")["issue_codes"]


def count(**updates):
    args = {
        "source_identity": CONTRACTS_SOURCE,
        "source_fields": ["fecha_de_firma", "id_contrato"],
        "records": 6488,
        "nonnull_contract_ids": 6488,
        "distinct_contract_ids": 6488,
        "period_field": "fecha_de_firma",
        "start": "2026-09-01",
        "end": "2026-09-02",
        "evidence": evidence(),
    }
    args.update(updates)
    return validate_contract_count(**args)


def test_signature_cohort_count_requires_complete_unique_ids_and_no_currency_assumption():
    good = count()
    assert good["accepted"]
    assert good["facts"]["contracts"] == 6488
    assert good["facts"]["currency"] is None
    assert good["facts"]["amount_aggregation_authorized"] is False
    assert "DUPLICATE_OR_MISSING_CONTRACT_ID" in count(distinct_contract_ids=6487)["issue_codes"]
    assert "DUPLICATE_OR_MISSING_CONTRACT_ID" in count(nonnull_contract_ids=6487)["issue_codes"]
    assert (
        "SIGNATURE_PERIOD_REQUIRED" in count(period_field="fecha_de_publicacion_del")["issue_codes"]
    )
    assert "PARTITION_PERIOD_EVIDENCE_MISMATCH" in count(end="2026-09-03")["issue_codes"]
    assert "INVALID_COUNT" in count(records=True)["issue_codes"]


def test_retained_metadata_matches_exact_pins_when_receipts_are_available():
    root = (
        Path(__file__).resolve().parents[2] / "artifacts/semantic-resolution-20260908/procurement"
    )
    if not (root / "jbjy-vk9h-metadata.json").exists():
        pytest.skip("sidecar receipts are intentionally not central registry inputs")
    for source, pin in SCHEMA_PINS.items():
        receipt = json.loads((root / (source.split(":")[1] + "-metadata.json")).read_text())
        assert schema_fingerprint(receipt["metadata"]["field_types"]) == pin["field_types_sha256"]
        changed = copy.deepcopy(receipt["metadata"]["field_types"])
        changed["unreviewed_added_field"] = "text"
        assert schema_fingerprint(changed) != pin["field_types_sha256"]
