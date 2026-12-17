"""Isolated P09 request/response contracts for the company procurement join.

Synthetic, clearly labeled rows only; no live source request and no real company.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

import cpdi_source_socrata as adapter
from cpdi_contracts import ContractViolation, canonical_json_hash
from cpdi_source_socrata import company_procurement as source, procurement_semantics as semantics

NIT = "900111222"


def _code(error: pytest.ExceptionInfo[ContractViolation]) -> str:
    return error.value.to_error_detail().code


def _metadata(source_identity: str, revision: object = 1790000000, **changes: str) -> dict:
    fields = {**semantics.COMPANY_PROCUREMENT_SCHEMA[source_identity], **changes}
    return {
        "id": source_identity.rsplit(":", 1)[1],
        "licenseId": "CC_40_BY_SA",
        "rowsUpdatedAt": revision,
        "columns": [
            {"fieldName": ":id", "dataTypeName": "meta_data"},
            {"fieldName": "unrelated_new_column", "dataTypeName": "text"},
            *({"fieldName": name, "dataTypeName": kind} for name, kind in fields.items()),
        ],
    }


def test_requests_bind_the_exact_base_nit_codes_and_half_open_cohort():
    registry = dict(source.registry_query(NIT))
    assert registry["$where"] == (
        "replace(replace(replace(nit, '.', ''), '-', ''), ' ', '') = '900111222'"
    )
    assert "nombre" not in registry["$select"]
    assert registry["$limit"] == str(source.REGISTRY_ROW_LIMIT + 1)
    reverse = dict(source.reverse_query(["70002", "70001"]))
    assert reverse["$where"] == "codigo IN ('70001','70002')"
    assert reverse["$select"] == ":id AS source_row_id,nit,codigo"
    rows = dict(source.contract_rows_query(["70001"], 2025))
    assert rows["$where"] == (
        "codigo_proveedor IN ('70001') AND fecha_de_firma >= '2025-01-01T00:00:00' "
        "AND fecha_de_firma < '2026-01-01T00:00:00'"
    )
    assert "proveedor_adjudicado" not in rows["$select"]
    assert "documento_proveedor" not in rows["$select"]
    groups = dict(source.contract_groups_query(["70001"], 2025))
    assert "count(distinct id_contrato) AS distinct_contract_ids" in groups["$select"]
    assert groups["$group"] == "codigo_proveedor"
    undated = dict(source.undated_groups_query(["70001"]))
    assert undated["$where"].endswith("fecha_de_firma IS NULL")
    assert source.query_sha256(source.registry_query(NIT)) == canonical_json_hash(
        [list(pair) for pair in source.registry_query(NIT)]
    )


@pytest.mark.parametrize(
    ("call", "code"),
    [
        (lambda: source.registry_query("900111222-7"), "COMPANY_PROCUREMENT_IDENTIFIER_INVALID"),
        (lambda: source.registry_query("090111222"), "COMPANY_PROCUREMENT_IDENTIFIER_INVALID"),
        (lambda: source.reverse_query(["0"]), "COMPANY_PROCUREMENT_PROVIDER_CODES_INVALID"),
        (lambda: source.reverse_query(["A-1"]), "COMPANY_PROCUREMENT_PROVIDER_CODES_INVALID"),
        (lambda: source.reverse_query(["1", "1"]), "COMPANY_PROCUREMENT_PROVIDER_CODES_INVALID"),
        (
            lambda: source.reverse_query([str(n) for n in range(1, 12)]),
            "COMPANY_PROCUREMENT_PROVIDER_CODES_INVALID",
        ),
        (lambda: source.contract_rows_query(["1"], 2021), "COMPANY_PROCUREMENT_YEAR_UNSUPPORTED"),
        (lambda: source.procurement_cohort(True), "COMPANY_PROCUREMENT_YEAR_UNSUPPORTED"),
    ],
)
def test_requests_refuse_guessed_identifiers_codes_and_periods(call, code):
    with pytest.raises(ContractViolation) as error:
        call()
    assert _code(error) == code


def test_metadata_binds_only_pinned_used_fields_and_a_positive_revision():
    for source_identity in semantics.COMPANY_PROCUREMENT_SCHEMA:
        result = source.validate_procurement_metadata(source_identity, _metadata(source_identity))
        assert result == {
            "rows_updated_at": 1790000000,
            "schema_sha256": canonical_json_hash(
                semantics.COMPANY_PROCUREMENT_SCHEMA[source_identity]
            ),
        }
    contracts = semantics.CONTRACTS_SOURCE
    for payload, code in (
        (_metadata(contracts, valor_del_contrato="text"), "COMPANY_PROCUREMENT_SCHEMA_CHANGED"),
        (_metadata(contracts, revision=0), "COMPANY_PROCUREMENT_REVISION_INVALID"),
        ({**_metadata(contracts), "id": "p6dx-8zbt"}, "COMPANY_PROCUREMENT_METADATA_INVALID"),
        (
            {**_metadata(contracts), "columns": _metadata(contracts)["columns"][:-1]},
            "COMPANY_PROCUREMENT_SCHEMA_CHANGED",
        ),
    ):
        with pytest.raises(ContractViolation) as error:
            source.validate_procurement_metadata(contracts, payload)
        assert _code(error) == code


def test_registry_rows_keep_scope_and_classify_codes_without_names():
    rows = source.normalize_registry_rows(
        [
            {
                "source_row_id": "row-a",
                "nit": "900.111.222",
                "codigo": "70001",
                "fecha_creacion": "2020-03-01T00:00:00.000",
            },
            {"source_row_id": "row-b", "nit": "900111222", "codigo": None},
            {"source_row_id": "row-c", "nit": "900111222", "codigo": "ABC"},
        ],
        NIT,
    )
    assert [row["code_status"] for row in rows] == ["supported", "missing", "unsupported"]
    assert rows[0]["registered_on"] == date(2020, 3, 1)
    assert rows[0]["provider_code"] == "70001" and rows[2]["provider_code"] is None
    assert "nit" not in rows[0]
    for payload, code in (
        (
            [{"source_row_id": "row-a", "nit": "9001112227", "codigo": "1"}],
            "COMPANY_PROCUREMENT_SCOPE_MISMATCH",
        ),
        (
            [{"source_row_id": "row-a", "nit": NIT, "nombre": "Synthetic"}],
            "COMPANY_PROCUREMENT_RESPONSE_INVALID",
        ),
        (
            [{"source_row_id": "row-a", "nit": NIT}, {"source_row_id": "row-a", "nit": NIT}],
            "COMPANY_PROCUREMENT_DUPLICATE_ROWS",
        ),
        (
            [{"source_row_id": f"row-{n}", "nit": NIT} for n in range(51)],
            "COMPANY_PROCUREMENT_REGISTRY_BOUND_EXCEEDED",
        ),
    ):
        with pytest.raises(ContractViolation) as error:
            source.normalize_registry_rows(payload, NIT)
        assert _code(error) == code


def test_reverse_rows_retain_only_a_same_identifier_flag():
    rows = source.normalize_reverse_rows(
        [
            {"source_row_id": "row-a", "nit": "900111222", "codigo": "70001"},
            {"source_row_id": "row-b", "nit": "800999888", "codigo": "70001"},
            {"source_row_id": "row-c", "nit": "CC 1234", "codigo": "70001"},
        ],
        ["70001"],
        NIT,
    )
    assert rows == [
        {"provider_code": "70001", "same_identifier": True},
        {"provider_code": "70001", "same_identifier": False},
        {"provider_code": "70001", "same_identifier": False},
    ]
    with pytest.raises(ContractViolation) as error:
        source.normalize_reverse_rows(
            [{"source_row_id": "row-a", "nit": NIT, "codigo": "99"}], ["70001"], NIT
        )
    assert _code(error) == "COMPANY_PROCUREMENT_SCOPE_MISMATCH"


def test_groups_and_contract_rows_fail_closed_on_scope_and_count_errors():
    groups = source.normalize_contract_groups(
        [
            {
                "codigo_proveedor": "70001",
                "records": "2",
                "contract_ids": "2",
                "distinct_contract_ids": "2",
                "value_count": "2",
                "value_sum": "4000000.50",
            }
        ],
        ["70001"],
    )
    assert groups[0]["value_sum"] == Decimal("4000000.50")
    assert source.normalize_contract_groups(
        [{"codigo_proveedor": "70001", "records": "1"}], ["70001"], undated=True
    ) == [{"provider_code": "70001", "records": 1}]
    for payload in (
        [
            {
                "codigo_proveedor": "70001",
                "records": "1",
                "contract_ids": "2",
                "distinct_contract_ids": "1",
                "value_count": "1",
                "value_sum": "1",
            }
        ],
        [
            {
                "codigo_proveedor": "99",
                "records": "1",
                "contract_ids": "1",
                "distinct_contract_ids": "1",
                "value_count": "0",
            }
        ],
        [
            {
                "codigo_proveedor": "70001",
                "records": "1",
                "contract_ids": "1",
                "distinct_contract_ids": "1",
                "value_count": "1",
            }
        ],
    ):
        with pytest.raises(ContractViolation) as error:
            source.normalize_contract_groups(payload, ["70001"])
        assert _code(error) == "COMPANY_PROCUREMENT_GROUP_INVALID"
    row = {
        "source_row_id": "row-1",
        "id_contrato": "CO1.PCCNTR.1",
        "codigo_proveedor": "70001",
        "nit_entidad": "899999001",
        "nombre_entidad": "Synthetic public buyer",
        "fecha_de_firma": "2025-02-10T00:00:00.000",
        "valor_del_contrato": "-5",
        "estado_contrato": "Activo",
    }
    rows, truncated = source.normalize_contract_rows([row], ["70001"], 2025)
    assert not truncated and rows[0]["value_status"] == "invalid"
    assert rows[0]["registered_value"] is None and rows[0]["signature_date"] == date(2025, 2, 10)
    for change, code in (
        ({"fecha_de_firma": "2026-01-01T00:00:00.000"}, "COMPANY_PROCUREMENT_SCOPE_MISMATCH"),
        ({"fecha_de_firma": None}, "COMPANY_PROCUREMENT_SCOPE_MISMATCH"),
        ({"codigo_proveedor": "70002"}, "COMPANY_PROCUREMENT_SCOPE_MISMATCH"),
        (
            {"fecha_de_firma": "2025-02-10T00:00:00+05:00"},
            "COMPANY_PROCUREMENT_SIGNATURE_DATE_INVALID",
        ),
    ):
        with pytest.raises(ContractViolation) as error:
            source.normalize_contract_rows([{**row, **change}], ["70001"], 2025)
        assert _code(error) == code
    sentinel = [{**row, "source_row_id": f"row-{n}"} for n in range(source.CONTRACT_ROW_LIMIT + 1)]
    rows, truncated = source.normalize_contract_rows(sentinel, ["70001"], 2025)
    assert truncated and len(rows) == source.CONTRACT_ROW_LIMIT


def _partition(**changes) -> dict:
    sources = {
        source_identity: {
            "schema_sha256": canonical_json_hash(fields),
            "rows_updated_before": 1790000000,
            "rows_updated_after": 1790000000,
            "retrieval_started_at": "2026-10-02T12:00:00+00:00",
            "retrieval_finished_at": "2026-10-02T12:00:09+00:00",
        }
        for source_identity, fields in semantics.COMPANY_PROCUREMENT_SCHEMA.items()
    }
    evidence = {
        "temporal_mode": "as_observed_source_snapshot",
        "partition_receipt_sha256": "a" * 64,
        "sources": sources,
    }
    for key, value in changes.items():
        if key in {"temporal_mode", "partition_receipt_sha256"}:
            evidence[key] = value
        else:
            sources[semantics.CONTRACTS_SOURCE][key] = value
    return evidence


def test_join_contract_is_exact_and_partition_guard_rejects_unstable_reads():
    contract = adapter.export_company_procurement_join_contract()
    assert contract["id"] == adapter.COMPANY_PROVIDER_BRIDGE_JOIN_ID
    assert contract["status"] == "executable_partition_guard"
    assert contract["source_schema"] == adapter.COMPANY_PROCUREMENT_SCHEMA
    assert "name-only identity" in contract["forbidden_inference"]
    assert "revenue or sales" in contract["measure"]["forbidden_inference"]
    assert contract["canonical_company_identity"] is False
    accepted = adapter.validate_company_procurement_partition(_partition())
    assert accepted["accepted"] and accepted["issue_codes"] == []
    assert accepted["facts"]["rows_updated_at"] == {
        semantics.PROVIDER_REGISTRY_SOURCE: 1790000000,
        semantics.CONTRACTS_SOURCE: 1790000000,
    }
    for changes, issue in (
        ({"rows_updated_after": 1790000001}, "SOURCE_DATA_REVISION_UNSTABLE_OR_MISSING"),
        ({"schema_sha256": "b" * 64}, "SOURCE_SCHEMA_MISMATCH"),
        ({"retrieval_finished_at": "2026-10-02T11:59:00+00:00"}, "RETRIEVAL_TIME_REVERSED"),
        ({"retrieval_started_at": "2026-10-02T12:00:00"}, "RETRIEVAL_TIME_REQUIRED"),
        ({"temporal_mode": "event_time_history"}, "TEMPORAL_CONTEXT_UNSUPPORTED"),
        ({"partition_receipt_sha256": "not-a-hash"}, "PARTITION_RECEIPT_REQUIRED"),
    ):
        result = adapter.validate_company_procurement_partition(_partition(**changes))
        assert not result["accepted"] and issue in result["issue_codes"]
        assert result["facts"] is None and result["raw_values_retained"] is False
    assert adapter.validate_company_procurement_partition({})["issue_codes"] == [
        "PARTITION_EVIDENCE_REQUIRED"
    ]
