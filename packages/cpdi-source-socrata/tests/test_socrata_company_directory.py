"""Socrata directory boundaries; optional checks use real retained observations.

No network mocks. Labelled UNIT-only name-quality inputs below are not source or
full-generation acceptance. Real checks require an actual completed refresh root.
"""

import json
import os
import sqlite3
from pathlib import Path

import pytest

from cpdi_contracts import ContractViolation
from cpdi_source_socrata.company_directory import (
    MAX_ROWS,
    PAGE_SIZE,
    RUES_ALL_FIELDS,
    RUES_CATEGORY,
    RUES_EVIDENCE,
    RUES_FIELDS,
    RUES_LEGAL_FORMS,
    RUES_MAX_ROWS,
    RUES_SELECT,
    SELECT,
    check_digit,
    count_rows,
    metadata_revision,
    normalized_name,
    page_query,
    parse_query,
    project_page,
    rues_count_rows,
    rues_cursor_literal,
    rues_filter,
    rues_metadata_revision,
    rues_project_page,
    rues_query,
    rues_seek_query,
    rues_traversal_contract,
)


@pytest.mark.parametrize("value", ["", "x", "*", "12", "0" * 9, "9" * 10, "%", "\x00abc"])
def test_query_invalid(value):
    with pytest.raises(ContractViolation):
        parse_query(value)


def test_token_normalization_never_makes_nequi_a_conequipos_prefix():
    assert not any(
        t.startswith(normalized_name("NEQUI")) for t in normalized_name("CONEQUIPOS").split()
    )
    assert normalized_name("ÁCME, S.A.S.") == "acme s a s"


def test_identifier_parser_does_not_silently_drop_a_digit_or_claim_source_dv():
    # Arithmetic boundary input, not a fabricated product company or acceptance record.
    base = str(8 * 10**8)
    dv = check_digit(base)
    parsed = parse_query(base + "-" + dv)
    assert parsed["value"] == base and parsed["check_digit"] == dv
    assert parsed["public_query"] != base
    with pytest.raises(ContractViolation):
        parse_query(base + "-" + str((int(dv) + 1) % 10))
    with pytest.raises(ContractViolation):
        parse_query(base + dv)


@pytest.mark.parametrize(
    "template",
    ["{b}", "{b}-{dv}", "{b} - {dv}", "{d}-{dv}", "NIT {d}-{dv}", "nit: {b}", "N.I.T. {b}-{dv}"],
)
def test_identifier_query_accepts_its_label_and_spaced_check_digit(template):
    # Arithmetic boundary input, not a fabricated product company or acceptance record.
    base = str(8 * 10**8 + 123)
    dv = check_digit(base)
    parsed = parse_query(template.format(b=base, d=f"{base[:3]}.{base[3:6]}.{base[6:]}", dv=dv))
    assert (parsed["kind"], parsed["value"], parsed["public_query"]) == ("nit", base, "******123")
    assert parsed["check_digit"] == (dv if "{dv}" in template else None)


def test_labelled_identifier_still_verifies_its_digit_and_never_becomes_a_name():
    base = str(8 * 10**8 + 123)
    with pytest.raises(ContractViolation):
        parse_query(f"NIT {base}-{(int(check_digit(base)) + 1) % 10}")
    # A label without a full identifier remains literal name text, never a guessed NIT.
    assert parse_query("NIT 800")["kind"] == "name"
    assert parse_query("Nitrogenados del Norte")["kind"] == "name"


@pytest.mark.parametrize(
    "payload",
    [[], [{"count": "0"}], [{"count": "250001"}], [{"count": 1}], [{"count": "1", "extra": "x"}]],
)
def test_bad_counts_fail_closed(payload):
    with pytest.raises(ContractViolation):
        count_rows(payload)


def test_page_plan_is_identity_only_totally_ordered_and_bounded():
    query = dict(page_query(0))
    assert query["$select"] == SELECT and query["$order"] == ":id"
    assert int(query["$limit"]) == PAGE_SIZE
    assert not any(k in SELECT for k in ("valor", "ingresos", "representante", "telefono"))
    with pytest.raises(ContractViolation):
        page_query(MAX_ROWS + 1)


def test_other_source_cannot_be_approved_by_matching_field_names():
    with pytest.raises(ContractViolation):
        metadata_revision({"id": "qmzu-gj57"})


def test_actual_retained_projection_is_literal_and_deterministic():
    root = os.environ.get("CPDI_COMPANY_DIRECTORY_TEST_ROOT")
    if not root:
        pytest.skip("Requires actual completed corporate directory; no fabricated rows substituted")
    path = Path(root) / "directory.sqlite"
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
        row = json.loads(
            db.execute("SELECT payload FROM directory_observation LIMIT 1").fetchone()[0]
        )
    source = {
        "source_row_id": row["source_row_id"],
        "nit": row["nit_literal"],
        "raz_n_social": row["name"],
        "a_o_de_corte": str(row["source_year"]),
    }
    projected = project_page(
        [source], revision_id=row["revision_id"], page_sha256=row["page_sha256"]
    )
    assert projected["observations"] == [row]
    assert row["check_digit"] is None and row["check_digit_status"] == "not_declared_by_source"
    with pytest.raises(ContractViolation):
        project_page(
            [source, source], revision_id=row["revision_id"], page_sha256=row["page_sha256"]
        )
    with pytest.raises(ContractViolation):
        project_page(
            [{**source, "representante": ""}],
            revision_id=row["revision_id"],
            page_sha256=row["page_sha256"],
        )


def _6cat_row(nit, year):
    # Public 6cat-2gcs row shapes before and after its 2026-09-16 update
    # (checked 2026-10-03); the row ID is a UNIT value, not a source row.
    return {
        "source_row_id": "row-unit~6cat",
        "nit": nit,
        "raz_n_social": "ECOPETROL S.A.",
        "a_o_de_corte": year,
    }


@pytest.mark.parametrize(("nit", "year"), [("899999068.00", "2025.00"), ("899999068.0", "2025")])
def test_6cat_decimal_number_serialisation_projects_like_the_integer_form(nit, year):
    evidence = {"revision_id": "a" * 64, "page_sha256": "b" * 64}
    before = project_page([_6cat_row("899999068", "2025")], **evidence)
    after = project_page([_6cat_row(nit, year)], **evidence)
    # Same candidate identity and observation whichever serialisation was read.
    assert after == before
    (observation,) = after["observations"]
    assert observation["nit_base"] == observation["nit_literal"] == "899999068"
    assert observation["source_year"] == 2025
    assert observation["calculated_check_digit"] == check_digit("899999068")
    # Re-projecting the retained observation (as source generations do) is stable.
    rebuilt = project_page(
        [_6cat_row(observation["nit_literal"], str(observation["source_year"]))], **evidence
    )
    assert rebuilt["observations"] == [observation]


@pytest.mark.parametrize(
    "nit", ["899999068.50", "899999068.01", "899999068.", "8.99999068E8", "899999068,00"]
)
def test_6cat_nit_with_a_fraction_stays_outside_scope(nit):
    page = project_page([_6cat_row(nit, "2025.00")], revision_id="a" * 64, page_sha256="b" * 64)
    assert page["observations"] == []
    assert page["excluded_rows"] == page["exclusions"]["outside_corporate_nit_scope"] == 1


@pytest.mark.parametrize("year", ["2025.50", "2025.01", "2025.", "2.025E3", "1999.00"])
def test_6cat_year_with_a_fraction_fails_closed(year):
    with pytest.raises(ContractViolation) as error:
        project_page([_6cat_row("899999068.00", year)], revision_id="a" * 64, page_sha256="b" * 64)
    assert error.value.to_error_detail().code == "DIRECTORY_YEAR_INVALID"


def test_rues_filter_exact_publisher_codes_labels_and_no_private_fields():
    where = rues_filter()
    assert "codigo_categoria_matricula='01'" in where
    assert f"categoria_matricula='{RUES_CATEGORY}'" in where
    assert set(RUES_LEGAL_FORMS) == {
        "03",
        "04",
        "05",
        "06",
        "07",
        "08",
        "09",
        "10",
        "11",
        "13",
        "16",
    }
    for code, label in RUES_LEGAL_FORMS.items():
        assert (
            f"(codigo_organizacion_juridica='{code}' AND organizacion_juridica='{label}')" in where
        )
    assert "codigo_tipo_sociedad" not in where
    assert not any(
        field in RUES_SELECT
        for field in ("representante", "numero_identificacion", "apellido", "direccion", "telefono")
    )
    assert len(RUES_ALL_FIELDS) == 36 and len(RUES_FIELDS) == 12
    assert RUES_EVIDENCE["reviewed_aggregate_totals"]["natural_marginal_total_difference"] == 7093
    count, page = dict(rues_query()), dict(rues_query(0))
    assert count["$where"] == page["$where"] == where
    assert count["$select"] == "count(*)" and page["$select"] == RUES_SELECT
    assert page["$order"] == ":id" and page["$limit"] == "5000"


@pytest.mark.parametrize(
    "payload",
    [[{"count": "9407309"}], [{"count": "3000001"}], [{"count": "0"}], [{"count": 2464111}], []],
)
def test_rues_filtered_count_rejects_unfiltered_total_or_invalid_shape(payload):
    with pytest.raises(ContractViolation):
        rues_count_rows(payload)


def test_rues_page_boundary_and_observed_category_count():
    assert rues_count_rows([{"count": "2464111"}]) == 2464111
    assert dict(rues_query(RUES_MAX_ROWS, 1))["$limit"] == "1"
    with pytest.raises(ContractViolation):
        rues_query(RUES_MAX_ROWS + 1)


def test_rues_other_source_and_private_payload_rejected():
    with pytest.raises(ContractViolation):
        rues_metadata_revision({"id": "6cat-2gcs"})
    with pytest.raises(ContractViolation):
        rues_project_page([{"representante_legal": ""}], revision_id="0" * 64, page_sha256="1" * 64)
    # Negative protocol envelopes, not fabricated company records.
    for category, org, label in [
        ("00", "01", "PERSONA NATURAL"),
        ("01", "00", ""),
        ("01", "16", "unbound label"),
    ]:
        with pytest.raises(ContractViolation):
            rues_project_page(
                [
                    {
                        "source_row_id": "invalid-scope-envelope",
                        "codigo_categoria_matricula": category,
                        "categoria_matricula": RUES_CATEGORY,
                        "codigo_organizacion_juridica": org,
                        "organizacion_juridica": label,
                    }
                ],
                revision_id="0" * 64,
                page_sha256="1" * 64,
            )


def test_rues_actual_retained_projection_and_dv_exclusion():
    root = os.environ.get("CPDI_RUES_DIRECTORY_TEST_ROOT")
    if not root:
        pytest.skip("Requires actual approved RUES acquisition; never fabricate positive companies")
    path = (Path(root) / "rues.sqlite").absolute()
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
        manifest = json.loads(db.execute("SELECT manifest FROM directory_snapshot").fetchone()[0])
        row_id, candidate_id, payload = db.execute(
            "SELECT source_row_id,candidate_id,payload FROM directory_observation LIMIT 1"
        ).fetchone()
        payload = json.loads(payload)
        sha = db.execute(
            "SELECT sha256 FROM rues_page WHERE offset=?", (payload["page_offset"],)
        ).fetchone()[0]
    source = {k: v for k, v in payload["source_fields"].items() if v is not None}
    source["source_row_id"] = row_id
    projected = rues_project_page([source], revision_id=manifest["revision_id"], page_sha256=sha)
    assert projected["observations"][0]["candidate_id"] == candidate_id
    source["digito_verificacion"] = str((int(source["digito_verificacion"]) + 1) % 10)
    rejected = rues_project_page([source], revision_id=manifest["revision_id"], page_sha256=sha)
    assert rejected["exclusions"]["invalid_dv"] == 1 and not rejected["observations"]


def test_seek_contract_keeps_exact_filter_projection_caps_and_separate_version():
    import hashlib

    contract = rues_traversal_contract()
    assert contract["version"] == "socrata-id-keyset/2"
    assert contract["resume_supported"] is False
    assert contract["evidence"]["server_order_not_python_string_order"] is True
    expected_hash = hashlib.sha256(
        json.dumps(
            {k: v for k, v in contract.items() if k != "contract_sha256"},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    assert expected_hash == contract["contract_sha256"]
    first = dict(rues_seek_query())
    assert first == {
        "$where": rues_filter(),
        "$select": RUES_SELECT,
        "$order": ":id",
        "$limit": "10000",
    }
    assert "$offset" not in first


@pytest.mark.parametrize("cursor", ["9", "10", "opaque'quote", "z~row", "a-row"])
def test_seek_cursor_literal_preserved_without_numeric_or_lexical_reordering(cursor):
    # Protocol literal inputs only, not fabricated company/source records.
    query = dict(rues_seek_query(cursor))
    assert (
        query["$where"] == f"({rues_filter()}) AND :id > '{cursor.replace(chr(39), chr(39) * 2)}'"
    )
    assert query["$order"] == ":id" and query["$select"] == RUES_SELECT
    assert dict(rues_seek_query(cursor, 1))["$limit"] == "1"
    assert rues_cursor_literal(cursor).startswith("'")


@pytest.mark.parametrize("cursor", [0, False, "", "a b", "x\\y", "x\n", "ñ", "x" * 101])
def test_seek_cursor_unsupported_literals_fail_closed(cursor):
    with pytest.raises(ContractViolation):
        rues_seek_query(cursor)


@pytest.mark.parametrize("limit", [0, 10001, True, 1.5])
def test_seek_page_cap_is_not_relaxed(limit):
    with pytest.raises(ContractViolation):
        rues_seek_query(limit=limit)


def test_rues_10k_is_separate_from_6cat_and_bounded_protocol_only():
    from cpdi_source_socrata.company_directory import PAGE_SIZE, RUES_PAGE_SIZE

    assert PAGE_SIZE == 5000 and RUES_PAGE_SIZE == 10000
    assert dict(page_query(0))["$limit"] == "5000"
    with pytest.raises(ContractViolation):
        page_query(0, 5001)
    assert dict(rues_seek_query(limit=10000))["$limit"] == "10000"
    evidence = rues_traversal_contract()["page_size_evidence"]
    assert evidence["status"] == "reviewed"
    assert evidence["receipt_sha256"] == (
        "4a4f62ca690ab1dd17a33c62436a1e178db53cf9ccdda14927f211055aa0f200"
    )
    assert evidence["limits"] == {
        "data_rows": 40001,
        "consumed_http_bytes": 33554432,
        "seconds": 300,
    }
    assert evidence["full_generation_approved"] is False
    assert evidence["new_worker_peak_memory_proven"] is False
    assert evidence["raw_http_body_equality_required"] is False


def test_unit_rues_10k_projection_boundary_without_company_fixtures():
    # Invalid empty records exercise allocation/shape gates only, never approval.
    with pytest.raises(ContractViolation) as error:
        rues_project_page([{}] * 10001, revision_id="a" * 64, page_sha256="b" * 64)
    assert error.value.to_error_detail().code == "DIRECTORY_PAGE_BOUND"
    with pytest.raises(ContractViolation) as error:
        rues_project_page([{}] * 10000, revision_id="a" * 64, page_sha256="b" * 64)
    assert error.value.to_error_detail().code != "DIRECTORY_PAGE_BOUND"


def _unit_rues_quality_row(row_id, name):
    """Synthetic UNIT protocol input, never a genuine company/source observation."""
    return {
        "source_row_id": row_id,
        "codigo_camara": "UNIT",
        "camara_comercio": "UNIT ONLY",
        "matricula": "UNIT",
        "nit": "800000000",
        "digito_verificacion": check_digit("800000000"),
        "razon_social": name,
        "codigo_organizacion_juridica": "16",
        "organizacion_juridica": RUES_LEGAL_FORMS["16"],
        "codigo_categoria_matricula": "01",
        "categoria_matricula": RUES_CATEGORY,
        "codigo_estado_matricula": "UNIT",
        "estado_matricula": "UNIT ONLY",
    }


@pytest.mark.parametrize(
    "name",
    [
        "UNIT\x01NAME",
        "UNIT\nNAME",
        "UNIT\tNAME",
        "UNIT\u200bNAME",
        "U" * 501,
        "",
        None,
        123,
        False,
        [],
        {},
    ],
)
def test_unit_bad_name_excluded_not_coerced_without_losing_page_ids(name):
    valid = _unit_rues_quality_row("unit-good", "UNIT ONLY ÁRBOL S.A.S.")
    invalid = _unit_rues_quality_row("unit-bad", name)
    alone = rues_project_page([valid], revision_id="a" * 64, page_sha256="b" * 64)
    page = rues_project_page([valid, invalid], revision_id="a" * 64, page_sha256="b" * 64)
    assert page["row_ids"] == ["unit-good", "unit-bad"]
    assert page["observations"] == alone["observations"]
    assert page["observations"][0]["source_fields"]["razon_social"] == valid["razon_social"]
    assert page["excluded_rows"] == page["exclusions"]["unusable_source_name"] == 1
    assert len(page["observations"]) + sum(page["exclusions"].values()) == len(page["row_ids"])
    assert invalid["razon_social"] is name


def test_unit_name_exclusion_does_not_weaken_duplicate_id_or_classification():
    bad = _unit_rues_quality_row("unit-bad", "UNIT\x01NAME")
    with pytest.raises(ContractViolation) as error:
        rues_project_page([bad, bad], revision_id="a" * 64, page_sha256="b" * 64)
    assert error.value.to_error_detail().code == "DIRECTORY_DUPLICATE_SOURCE_ROW"
    bad["codigo_categoria_matricula"] = "02"
    with pytest.raises(ContractViolation) as error:
        rues_project_page([bad], revision_id="a" * 64, page_sha256="b" * 64)
    assert error.value.to_error_detail().code == "DIRECTORY_CORPORATE_FILTER_DRIFT"


def test_unit_other_fields_still_fail_closed_and_exclusion_priority_is_stable():
    bad = _unit_rues_quality_row("unit-bad", "UNIT\x01NAME")
    bad["nit"] = "UNIT INVALID"
    page = rues_project_page([bad], revision_id="a" * 64, page_sha256="b" * 64)
    assert page["excluded_rows"] == page["exclusions"]["invalid_nit"] == 1
    assert page["exclusions"]["unusable_source_name"] == 0
    bad["camara_comercio"] = "UNIT\x01CHAMBER"
    with pytest.raises(ContractViolation) as error:
        rues_project_page([bad], revision_id="a" * 64, page_sha256="b" * 64)
    assert error.value.to_error_detail().code == "DIRECTORY_ROW_TYPES"
