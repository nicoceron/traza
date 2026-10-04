"""The six SECOP definitions and the Socrata plans built from them (no network)."""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime
from pathlib import Path

import pytest

from cpdi_contracts import ContractViolation
from cpdi_lakehouse import FullSnapshot, Incremental, KeyNormaliser, Mapped
from cpdi_source_socrata import (
    SECOP_BIDS,
    SECOP_CONTRACTS,
    SECOP_PLANS,
    SECOP_PROCESSES,
    SECOP_TABLES,
    bind_table_schema,
    parse_table_window_counts,
    table_definition,
    table_header,
    table_page_query,
    table_scope,
    table_updated_since,
    table_window_count_query,
)
from cpdi_source_socrata.company_directory import check_digit

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures/sources/socrata/secop"
DATASETS = {
    "secop.processes": ("p6dx-8zbt", 59),
    "secop.contracts": ("jbjy-vk9h", 95),
    "secop.plans": ("9sue-ezhx", 32),
    "secop.contract_changes": ("u8cx-r425", 35),
    "secop.bids": ("hgi6-6wh3", 9),
    "secop.suppliers": ("qmzu-gj57", 26),
}
PERSONAL = (
    "nombre_del_adjudicador",
    "nombre_representante_legal",
    "identificaci_n_representante_legal",
    "n_mero_de_cuenta",
    "nombre_del_banco",
    "nombre_supervisor",
    "n_mero_de_documento_supervisor",
    "nombre_ordenador_del_gasto",
    "correo_del_contacto",
    "telefono_del_contacto",
    "nombre_del_contacto",
    "telefono",
    "correo",
    "direccion",
    "n_mero_doc_representante_legal",
    "correo_representante_legal",
    "autor_version",
)


def metadata(table_id: str) -> dict:
    return json.loads((FIXTURES / table_id / "metadata.json").read_text(encoding="utf-8"))


def test_six_tables_cover_the_six_datasets_with_every_field_classified_once():
    assert {item.table_id for item in SECOP_TABLES} == set(DATASETS)
    for definition in SECOP_TABLES:
        dataset_id, fields = DATASETS[definition.table_id]
        assert definition.source.dataset_id == dataset_id
        assert len(definition.fields) == fields
        assert len({item.source for item in definition.fields}) == fields
        assert definition.source.licence == "CC-BY-SA-4.0"
        assert table_definition(definition.table_id) is definition


@pytest.mark.parametrize("definition", SECOP_TABLES, ids=lambda item: item.table_id)
def test_recorded_live_metadata_binds_exactly(definition):
    binding = bind_table_schema(definition, metadata(definition.table_id))
    assert (binding.status, binding.code, binding.unclassified) == ("bound", None, ())
    assert binding.licence_id == "CC_40_BY_SA"


def test_personal_data_is_excluded_and_never_requested():
    for definition in SECOP_TABLES:
        fetched = set(table_header(definition))
        for field in PERSONAL:
            assert field not in fetched
        for item in definition.excluded():
            assert item.use.reason and item.source not in fetched


def test_table_keys_and_refresh_strategies():
    assert isinstance(SECOP_PROCESSES.refresh, FullSnapshot)
    assert isinstance(SECOP_BIDS.refresh, Incremental)
    assert SECOP_CONTRACTS.row_key.column == "contract_id"
    assert SECOP_CONTRACTS.row_key.latest == ("updated_on",)
    assert table_header(SECOP_BIDS)[:2] == (":id", ":updated_at")
    assert table_header(SECOP_PROCESSES)[:2] == (":id", "entidad")
    nits = [
        column.name
        for definition in SECOP_TABLES
        for column in definition.columns()
        if column.role == "nit"
    ]
    assert "buyer_nit" in nits and "supplier_nit" in nits and "bidder_nit" in nits


def test_definition_hashes_change_with_the_definition():
    hashes = {definition.definition_sha256 for definition in SECOP_TABLES}
    assert len(hashes) == 6
    assert all(len(value) == 64 for value in hashes)


def test_schema_drift_is_reported_by_kind():
    payload = metadata("secop.processes")
    retyped = json.loads(json.dumps(payload))
    next(c for c in retyped["columns"] if c["fieldName"] == "precio_base")["dataTypeName"] = "text"
    assert bind_table_schema(SECOP_PROCESSES, retyped).retyped == ("precio_base",)
    removed = json.loads(json.dumps(payload))
    removed["columns"] = [c for c in removed["columns"] if c["fieldName"] != "nit_entidad"]
    binding = bind_table_schema(SECOP_PROCESSES, removed)
    assert (binding.status, binding.missing) == ("broken", ("nit_entidad",))
    added = json.loads(json.dumps(payload))
    added["columns"].append({"fieldName": "correo_nuevo", "dataTypeName": "text"})
    assert bind_table_schema(SECOP_PROCESSES, added).status == "drift"
    gone = json.loads(json.dumps(payload))
    gone["columns"] = [c for c in gone["columns"] if c["fieldName"] != "nombre_del_adjudicador"]
    binding = bind_table_schema(SECOP_PROCESSES, gone)
    assert (binding.status, binding.excluded_absent) == ("bound", ("nombre_del_adjudicador",))
    assert bind_table_schema(SECOP_PROCESSES, {**payload, "id": "zzzz-zzzz"}).code == (
        "TABLE_SOURCE_IDENTITY_CHANGED"
    )
    assert bind_table_schema(SECOP_PROCESSES, {**payload, "licenseId": "X"}).code == (
        "TABLE_SOURCE_TERMS_CHANGED"
    )


def test_keyset_page_queries_select_only_reviewed_fields():
    query = dict(table_page_query(SECOP_PROCESSES, where=None, after=None, limit=100_000))
    assert query["$select"].split(",") == list(table_header(SECOP_PROCESSES))
    assert query["$order"] == ":id ASC" and query["$limit"] == "100000"
    assert "$where" not in query
    query = dict(
        table_page_query(
            SECOP_PLANS, where=table_scope(SECOP_PLANS), after="row-4hjf.ydea_88m9", limit=5
        )
    )
    assert query["$where"] == "(annio >= 2022) AND (:id > 'row-4hjf.ydea_88m9')"
    with pytest.raises(ContractViolation):
        table_page_query(SECOP_PROCESSES, where=None, after="row-x' OR 1=1", limit=5)
    since = table_updated_since(datetime(2026, 10, 3, 6, 28, 4, 963000, tzinfo=UTC))
    assert since == ":updated_at >= '2026-10-03T06:28:04.963'"


def test_grouped_counts_cover_every_window_and_drop_out_of_scope_years():
    assert dict(table_window_count_query(SECOP_CONTRACTS)) == {
        "$select": "date_extract_y(fecha_de_firma) AS y, count(*) AS n",
        "$group": "y",
    }
    counts = parse_table_window_counts(
        SECOP_CONTRACTS,
        [
            {"y": "2015", "n": "10"},
            {"y": "2026", "n": "891420"},
            {"y": "2027", "n": "3"},
            {"n": "427484"},
        ],
        2026,
    )
    assert counts["2015"] == 10 and counts["ge2027"] == 3 and counts["null"] == 427484
    assert counts["lt2015"] == 0 and len(counts) == 15
    plans = parse_table_window_counts(
        SECOP_PLANS,
        [
            {"y": "2016", "n": "260606"},
            {"y": "2025", "n": "2566926"},
            {"y": "2027", "n": "1024"},
            {"n": "9"},
        ],
        2026,
    )
    assert plans == {"2022": 0, "2023": 0, "2024": 0, "2025": 2566926, "2026": 0, "ge2027": 1024}
    for bad in (
        [{"y": "2020", "n": "-1"}],
        [{"y": "x", "n": "1"}],
        {"n": "1"},
        [{"n": "1", "z": 1}],
    ):
        with pytest.raises(ContractViolation):
            parse_table_window_counts(SECOP_CONTRACTS, bad, 2026)


def test_sql_check_digit_matches_the_directory_reference_implementation():
    generator = random.Random(20261003)  # noqa: S311 - a reproducible sample, not a secret
    bases = [str(generator.randrange(800_000_000, 1_000_000_000)) for _ in range(3000)]
    bases += ["800000000", "899999999", "900000000", "999999999"]
    assert KeyNormaliser().apply("cpdi_nit_check_digit", bases) == [
        check_digit(base) for base in bases
    ]


def test_mapped_columns_cover_what_the_procurement_api_reads():
    def mapped(definition):
        return {item.use.name for item in definition.fields if isinstance(item.use, Mapped)}

    assert {
        "title",
        "description",
        "buyer_nit",
        "buyer_department",
        "buyer_municipality",
        "modality",
        "status",
        "opening_status",
        "unspsc",
        "additional_unspsc",
        "base_price",
        "published_on",
        "offer_deadline_at",
        "award_supplier_nit",
        "award_value",
        "response_count",
        "secop_url",
    } <= mapped(SECOP_PROCESSES)
    assert {
        "contract_id",
        "purchase_process_id",
        "supplier_nit",
        "supplier_is_sme",
        "value",
        "amount_paid",
        "signed_on",
        "starts_on",
        "ends_on",
        "extendable",
        "days_added",
        "secop_url",
    } <= mapped(SECOP_CONTRACTS)
    assert {
        "expected_start_month",
        "expected_value",
        "year",
        "unspsc_codes",
        "buyer_nit",
    } <= mapped(SECOP_PLANS)
