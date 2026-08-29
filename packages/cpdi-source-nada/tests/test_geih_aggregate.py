from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pyarrow as pa
import pytest

from cpdi_source_nada import (
    GEIH_2026_DICTIONARY_SHA256,
    GEIH_2026_VARIABLE_FIELDS,
    NADA_GEIH_AGGREGATE_TABLE_CONTRACT,
    GeihAggregateContext,
    GeihIndicatorSpec,
    GeihNormalizationError,
    load_geih_2026_mapping,
    normalize_geih_aggregates,
)

ROOT = Path(__file__).resolve().parents[3]
MAPPING_FIXTURE = ROOT / "fixtures" / "sources" / "nada" / "geih-2026-labor-mapping.json"


def mapping():
    return load_geih_2026_mapping(MAPPING_FIXTURE, "2026-01")


def context(**changes):
    values = {
        "package_period": "2026-01",
        "source_asset_id": "asset-geih-2026-01",
        "source_revision_id": "revision-geih-2026-01",
        "evidence_id": "evidence-geih-2026-01",
        "evidence_type": "source_revision_receipt",
        "geography_version_id": "divipola-reviewed-2026",
        "geography_map": {"05": "05"},
    }
    values.update(changes)
    return GeihAggregateContext(**values)


def rows(count: int = 5) -> list[dict[str, object]]:
    return [
        {
            "PERIODO": "2026-01",
            "PER": 2026,
            "MES": 1,
            "DPTO": "05",
            "AREA": "00",
            "CLASE": "Cabecera",
            "FEX_C18": float(index + 1),
            "FT": 1 if index != 3 else 0,
            "FFT": 0 if index != 3 else 1,
            "PET": 1,
            "OCI": 1 if index in (0, 1, 3) else 0,
            "DSI": 0 if index in (0, 1, 3) else 1,
        }
        for index in range(count)
    ]


def table(payload: list[dict[str, object]]) -> pa.Table:
    return pa.Table.from_pylist(payload)


def test_contract_is_explicit_silver_aggregate_only_surface() -> None:
    assert NADA_GEIH_AGGREGATE_TABLE_CONTRACT.zone == "silver"
    assert NADA_GEIH_AGGREGATE_TABLE_CONTRACT.table_name == "labor_geih_aggregates"
    assert [column.name for column in NADA_GEIH_AGGREGATE_TABLE_CONTRACT.columns] == [
        "domain",
        "metric_code",
        "geography_code",
        "geography_version_id",
        "period_start",
        "period_end",
        "period_semantics",
        "entity_id",
        "entity_type",
        "indicator_value",
        "unit",
        "estimate_status",
        "quality_status",
        "source_asset_id",
        "source_revision_id",
        "evidence_id",
        "evidence_type",
        "geography_resolution_status",
        "geography_resolution_method",
        "entity_resolution_status",
    ]


def test_reviewed_mapping_loads_with_dictionary_hash_and_table_context() -> None:
    reviewed = mapping()
    assert reviewed.dictionary_sha256 == GEIH_2026_DICTIONARY_SHA256
    assert reviewed.package_period == "2026-01"
    assert reviewed.source_table_ids["OCI"] == ("SAS60NAL2401",)
    assert reviewed.source_table_ids["DSI"] == ("SAS70NAL2401",)
    assert {
        name: getattr(reviewed, name) for name in GEIH_2026_VARIABLE_FIELDS
    } == GEIH_2026_VARIABLE_FIELDS


def test_normalizer_emits_weighted_rates_and_preserves_domain_grain() -> None:
    result = normalize_geih_aggregates(table(rows()), mapping(), context())

    assert result.schema.names == [
        column.name for column in NADA_GEIH_AGGREGATE_TABLE_CONTRACT.columns
    ]
    output = result.to_pylist()
    assert len(output) == 2
    by_metric = {row["metric_code"]: row for row in output}
    employment = by_metric["employment_rate__area_00__domain_cabecera"]
    participation = by_metric["labor_force_participation_rate__area_00__domain_cabecera"]
    assert employment["indicator_value"] == pytest.approx(46.6666666667)
    assert participation["indicator_value"] == pytest.approx(73.3333333333)
    assert employment["estimate_status"] == "provisional"
    assert employment["quality_status"] == "pass"
    assert employment["entity_id"] is None
    assert employment["entity_type"] is None
    assert employment["geography_resolution_status"] == "resolved"
    assert employment["entity_resolution_status"] == "not_applicable"


def test_dsi_is_not_silently_promoted_to_unemployment() -> None:
    result = normalize_geih_aggregates(table(rows()), mapping(), context())
    assert all("unemployment" not in metric for metric in result.column("metric_code").to_pylist())
    with pytest.raises(GeihNormalizationError, match="GEIH_UNEMPLOYMENT_SEMANTICS_UNREVIEWED"):
        normalize_geih_aggregates(
            table(rows()),
            mapping(),
            context(),
            indicators=(
                GeihIndicatorSpec(
                    metric_code="unemployment_rate",
                    numerator_field="DSI",
                    denominator_field="FT",
                    numerator_semantics="unemployed population",
                    denominator_semantics="labor-force population",
                ),
            ),
        )


def test_insufficient_cells_are_suppressed_without_imputation() -> None:
    result = normalize_geih_aggregates(table(rows(4)), mapping(), context())
    output = result.to_pylist()
    assert {row["indicator_value"] for row in output} == {None}
    assert {row["estimate_status"] for row in output} == {"suppressed"}
    assert {row["quality_status"] for row in output} == {"warning"}


def test_missing_indicator_cell_is_not_imputed_and_is_marked_warning() -> None:
    payload = rows()
    payload[0]["OCI"] = None
    result = normalize_geih_aggregates(table(payload), mapping(), context(), minimum_cells=4)
    employment = next(
        row for row in result.to_pylist() if row["metric_code"].startswith("employment_rate")
    )
    assert employment["indicator_value"] == pytest.approx(42.8571428571)
    assert employment["quality_status"] == "warning"


@pytest.mark.parametrize(
    ("payload_change", "code"),
    [
        (lambda payload: payload[0].update({"FEX_C18": -1}), "GEIH_INVALID_WEIGHT"),
        (lambda payload: payload[0].update({"NOMBRE": "person"}), "GEIH_RAW_PERSON_FIELDS"),
    ],
)
def test_invalid_or_personal_input_fails_closed(payload_change, code: str) -> None:
    payload = rows()
    payload_change(payload)
    with pytest.raises(GeihNormalizationError) as error:
        normalize_geih_aggregates(table(payload), mapping(), context())
    assert error.value.code == code


def test_hash_mismatch_and_ambiguous_geography_fail_closed() -> None:
    with pytest.raises(GeihNormalizationError, match="GEIH_MAPPING_HASH_MISMATCH"):
        normalize_geih_aggregates(
            table(rows()), replace(mapping(), dictionary_sha256="0" * 64), context()
        )
    with pytest.raises(GeihNormalizationError) as error:
        normalize_geih_aggregates(
            table(rows()), mapping(), context(geography_map={"05": ["05", "08"]})
        )
    assert error.value.code == "GEIH_GEOGRAPHY_AMBIGUOUS"


def test_period_evidence_and_row_caps_fail_closed() -> None:
    with pytest.raises(GeihNormalizationError, match="GEIH_EVIDENCE_MISSING"):
        normalize_geih_aggregates(table(rows()), mapping(), context(evidence_id=""))
    mismatched = rows()
    mismatched[0]["MES"] = 2
    with pytest.raises(GeihNormalizationError, match="GEIH_PERIOD_MISMATCH"):
        normalize_geih_aggregates(table(mismatched), mapping(), context())
    with pytest.raises(GeihNormalizationError, match="GEIH_ROW_CAP"):
        normalize_geih_aggregates(table(rows()), mapping(), context(), max_rows=4)
    with pytest.raises(GeihNormalizationError, match="GEIH_BYTE_CAP"):
        normalize_geih_aggregates(table(rows()), mapping(), context(), max_input_bytes=1)
    with pytest.raises(GeihNormalizationError, match="GEIH_TIMEOUT"):
        normalize_geih_aggregates(table(rows()), mapping(), context(), timeout_seconds=1e-12)


def test_empty_package_input_fails_closed() -> None:
    with pytest.raises(GeihNormalizationError, match="GEIH_PACKAGE_MISSING"):
        normalize_geih_aggregates([], mapping(), context())
