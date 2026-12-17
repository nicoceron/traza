"""Pure, synthetic source-boundary fixtures; no network or runtime mocks."""

from copy import deepcopy

import pytest
from pydantic import ValidationError

from cpdi_contracts import ContractViolation, canonical_json_hash
from cpdi_contracts.opportunities import SOURCES, BuyerScope, BuyerSnapshot
from cpdi_source_socrata.opportunity_discovery import (
    PROJECTIONS,
    normalize_snapshot,
    query_parameters,
    used_schema,
    validate_metadata,
    validate_scope,
)

STAMP = "2026-09-11T12:00:00+00:00"


def scope(stage="plans", **changes):
    return BuyerScope(stage=stage, term="aseo", year=2025, **changes)


def metadata(request):
    return {
        "id": SOURCES[request.stage],
        "licenseId": "CC_40_BY_SA",
        "rowsUpdatedAt": 1789100000,
        "columns": [
            {"fieldName": name, "dataTypeName": kind} for name, kind in used_schema(request).items()
        ],
    }


def source_row(request, row_id="row-synthetic-001"):
    values = {
        "record_id": "literal-record-001",
        "buyer_name": "Entidad sintética de prueba",
        "buyer_identifier": "000123",
        "buyer_department": "ANTIOQUIA" if request.stage == "processes" else "Antioquia",
        "buyer_city": "Municipio sintético",
        "description": "Servicio de aseo sintético para pruebas",
        "classification": None,
        "source_status": None,
        "reference_date": "2025-02-01T00:00:00",
        "end_date": None,
        "source_url": {"url": "https://community.secop.gov.co/Public/Tendering/Notice"},
    }
    row = {field: values[alias] for alias, field, _ in PROJECTIONS[request.stage]}
    row["source_row_id"] = row_id
    if request.stage == "plans":
        row["annio"] = "2025"
    return row


def normalize(request, rows):
    meta = metadata(request)
    return normalize_snapshot(request, rows, meta, deepcopy(meta), observed_at=STAMP)


@pytest.mark.parametrize(
    ("stage", "record", "description", "cohort"),
    [
        ("plans", "identificador_unico", "descripcion", "annio=2025"),
        (
            "processes",
            "id_del_proceso",
            "descripci_n_del_procedimiento",
            "fecha_de_publicacion_del",
        ),
        ("contracts", "id_contrato", "descripcion_del_proceso", "fecha_de_firma"),
    ],
)
def test_closed_query(stage, record, description, cohort):
    request = scope(stage, limit=50)
    query = dict(query_parameters(request))
    assert query["$select"].startswith(":id AS source_row_id,")
    assert record in query["$select"].split(",")
    assert query["$where"].startswith(f"upper({description}) like '%ASEO%'")
    assert cohort in query["$where"]
    assert query["$limit"] == "51" and query["$order"] == ":id ASC"
    assert set(query) == {"$select", "$where", "$limit", "$order"}
    assert not any(word in query["$select"] for word in ("valor", "proveedor", "contacto", "*"))


def test_apostrophe_is_literal_and_not_query_capability():
    request = BuyerScope(stage="plans", term="o'brien OR true --", year=2025)
    assert dict(query_parameters(request))["$where"] == (
        "upper(descripcion) like '%O''BRIEN OR TRUE --%' AND annio=2025"
    )


@pytest.mark.parametrize("term", ["%aseo", "a_seo", "a\\seo", "a;seo", "https://x.test", "a\nseo"])
def test_forbidden_literal_capabilities(term):
    with pytest.raises(ContractViolation):
        validate_scope({"stage": "plans", "term": term, "year": 2025})


def test_closed_scope_and_department_mapping():
    with pytest.raises(ContractViolation):
        validate_scope({"stage": "plans", "term": "aseo", "year": 2025, "url": "x"})
    with pytest.raises(ContractViolation):
        validate_scope(scope("contracts", department="00"))
    with pytest.raises(ValidationError):
        scope("plans", department="05")
    with pytest.raises(ContractViolation):
        validate_scope(scope().model_copy(update={"limit": 51}))
    assert (
        "departamento='Distrito Capital de Bogotá'"
        in dict(query_parameters(scope("contracts", department="11")))["$where"]
    )
    assert (
        "upper(departamento_entidad)='ANTIOQUIA'"
        in dict(query_parameters(scope("processes", department="05")))["$where"]
    )


@pytest.mark.parametrize("stage", SOURCES)
def test_metadata_must_match_exact_used_schema(stage):
    request = scope(stage)
    original = metadata(request)
    assert validate_metadata(request, original).schema_sha256 == canonical_json_hash(
        used_schema(request)
    )
    for column_index in range(len(original["columns"])):
        changed = deepcopy(original)
        changed["columns"][column_index]["dataTypeName"] = "unsupported"
        with pytest.raises(ContractViolation) as failure:
            validate_metadata(request, changed)
        assert failure.value.to_error_detail().code == "BUYER_SCHEMA_CHANGED"
    missing = deepcopy(original)
    missing["columns"].pop()
    with pytest.raises(ContractViolation):
        validate_metadata(request, missing)
    duplicate = deepcopy(original)
    duplicate["columns"].append(duplicate["columns"][0])
    with pytest.raises(ContractViolation):
        validate_metadata(request, duplicate)


def test_metadata_revision_drift_identity_and_missing_revision():
    request = scope()
    before, after = metadata(request), metadata(request)
    after["rowsUpdatedAt"] += 1
    with pytest.raises(ContractViolation) as failure:
        normalize_snapshot(request, [], before, after, observed_at=STAMP)
    assert failure.value.to_error_detail().code == "BUYER_SOURCE_CHANGED"
    for field, value in (("rowsUpdatedAt", None), ("rowsUpdatedAt", True), ("id", "p6dx-8zbt")):
        broken = {**before, field: value}
        with pytest.raises(ContractViolation):
            validate_metadata(request, broken)


@pytest.mark.parametrize("stage", SOURCES)
def test_literal_identity_optional_fields_and_snapshot_hash(stage):
    request = scope(stage)
    row = source_row(request)
    for alias, field, _ in PROJECTIONS[stage]:
        if alias in {"reference_date", "end_date", "classification", "source_status"}:
            row.pop(field)
    result = normalize(request, [row])
    assert result.rows[0].record_id == "literal-record-001"
    assert result.rows[0].source_row_id == "row-synthetic-001"
    assert result.rows[0].buyer_identifier == "000123"
    assert result.rows[0].classification is None
    assert result.rows[0].source_status is None
    assert result.rows[0].reference_date is None
    assert result.projection_sha256 == canonical_json_hash(
        [r.model_dump(mode="json") for r in result.rows]
    )
    assert BuyerSnapshot.model_validate_json(result.model_dump_json()) == result
    assert normalize(request, [row]).snapshot_id == result.snapshot_id


@pytest.mark.parametrize("stage", SOURCES)
def test_missing_required_or_extra_fields_fail_whole_projection(stage):
    request = scope(stage)
    fields = {alias: field for alias, field, _ in PROJECTIONS[stage]}
    for required in (
        "source_row_id",
        fields["record_id"],
        fields["buyer_name"],
        fields["description"],
    ):
        row = source_row(request)
        del row[required]
        with pytest.raises(ContractViolation):
            normalize(request, [row])
    row = {**source_row(request), "valor_del_contrato": "123"}
    with pytest.raises(ContractViolation):
        normalize(request, [row])


def test_sentinel_validated_truncated_not_deduped_by_record_id():
    request = scope(limit=1)
    rows = [source_row(request, f"row-{index}") for index in range(2)]
    result = normalize(request, rows)
    assert result.truncated and result.returned_count == 1
    assert result.rows[0].source_row_id == "row-0"
    request_two = scope(limit=2)
    assert normalize(request_two, rows).returned_count == 2
    rows[1]["source_row_id"] = rows[0]["source_row_id"]
    with pytest.raises(ContractViolation):
        normalize(request, rows)
    rows[1].pop("source_row_id")
    with pytest.raises(ContractViolation):
        normalize(request, rows)
    with pytest.raises(ContractViolation):
        normalize(request, [source_row(request, str(i)) for i in range(3)])


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "https://evil.test/a",
        "http://www.datos.gov.co/a",
        "https://u:p@www.datos.gov.co/a",
        "https://www.datos.gov.co:bad/a",
    ],
)
def test_unsafe_source_url_is_withheld_with_limitation(url):
    request = scope()
    row = source_row(request)
    row["url_proceso"] = {"url": url}
    result = normalize(request, [row])
    assert result.rows[0].source_url is None
    assert any("Enlace fuente" in item for item in result.limitations)


def test_stage_cohort_match_and_number_type_are_checked():
    request = scope("contracts", department="05")
    for field, value in (
        ("fecha_de_firma", "2024-01-01T00:00:00"),
        ("fecha_de_firma", "not-a-date"),
        ("departamento", "Caldas"),
        ("descripcion_del_proceso", "unrelated literal"),
        ("nit_entidad", 1.25),
        ("nit_entidad", True),
        ("nit_entidad", "NaN"),
    ):
        row = {**source_row(request), field: value}
        with pytest.raises(ContractViolation):
            normalize(request, [row])
    plan = scope()
    with pytest.raises(ContractViolation):
        normalize(plan, [{**source_row(plan), "annio": "2024"}])
    row = {**source_row(plan), "fecha_esperada_de_inicio": "MES DE MARZO"}
    assert normalize(plan, [row]).rows[0].reference_date == "MES DE MARZO"


def test_declared_metadata_number_type_and_safe_errors():
    assert used_schema(scope("contracts"))["nit_entidad"] == "number"
    assert used_schema(scope("plans"))["annio"] == "number"
    request = scope()
    row = source_row(request)
    row["descripcion"] = "sensitive source fragment"
    with pytest.raises(ContractViolation) as failure:
        normalize(request, [row])
    assert "sensitive" not in str(failure.value)
    assert failure.value.to_error_detail().details == {"stage": "plans"}


def test_exact_fifty_rows_plus_sentinel_and_nested_projection_is_closed():
    request = scope(limit=50)
    rows = [source_row(request, f"synthetic-row-{index:03}") for index in range(51)]
    result = normalize(request, rows)
    assert result.returned_count == 50 and result.truncated
    assert len(result.rows) == 50
    with pytest.raises(ContractViolation):
        normalize(request, [*rows, source_row(request, "overflow")])
    rows[0]["url_proceso"] = {
        "url": "https://www.datos.gov.co/d/9sue-ezhx",
        "supplier": "forbidden",
    }
    with pytest.raises(ContractViolation):
        normalize(request, rows)
