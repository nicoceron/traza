import pytest

from cpdi_contracts import ContractViolation
from cpdi_source_socrata.decision_reads import (
    RECIPES,
    compare_periods,
    current_decision_year,
    normalize_rows,
    query_parameters,
    recipe_request,
)


def crop(**values):
    return {
        "crop_code": "1",
        "crop": "Synthetic crop",
        "physical_state": "Fresh",
        "cycle": "Permanent",
        "records": "3",
        "production_tonnes": "20",
        "harvested_hectares": "4",
        "production_count": "3",
        "area_count": "3",
        **values,
    }


@pytest.mark.parametrize("value", ["NaN", "inf", "-1", True, "bad"])
def test_invalid_numeric_values_rejected(value):
    with pytest.raises(ContractViolation):
        normalize_rows(RECIPES["crop-supply"], [crop(production_tonnes=value)], 2024)


def test_null_and_zero_denominators_are_not_fabricated_values():
    r = RECIPES["crop-supply"]
    assert normalize_rows(r, [crop(harvested_hectares="0")], 2024)[0]["yield_t_ha"] is None
    assert normalize_rows(r, [crop(production_tonnes=None)], 2024)[0]["yield_t_ha"] is None
    assert normalize_rows(r, [crop()], 2024)[0]["yield_t_ha"] == 5


def test_no_privacy_fields_or_duplicate_grains_or_truncated_success():
    r = RECIPES["crop-supply"]
    for payload in ([crop(email="private")], [crop(), crop()], [crop()] * 1001):
        with pytest.raises(ContractViolation):
            normalize_rows(r, payload, 2024)


def test_comparison_requires_same_physical_state_and_nonzero_baseline():
    r = RECIPES["crop-supply"]
    prior = normalize_rows(r, [crop()], 2023)
    current = normalize_rows(r, [crop(production_tonnes="30")], 2024)
    assert compare_periods(r, prior + current, 2024)[0]["change_percent"] == 50
    current[0]["physical_state"] = "Dried"
    assert compare_periods(r, prior + current, 2024)[0]["change_percent"] is None


def test_no_tourism_cohort_growth_or_duplicate_contract_value():
    assert compare_periods(RECIPES["tourism-register"], [], 2024) == []
    r = normalize_rows(
        RECIPES["public-contracts"],
        [
            {
                "category": "test",
                "records": "3",
                "contracts": "2",
                "value_cop": "120",
                "value_count": "3",
            }
        ],
        2024,
    )[0]
    assert r["value_cop"] is None
    assert r["warnings"]


@pytest.mark.parametrize(
    "arguments",
    [
        ("unknown", "05", 2024),
        ("crop-supply", "05' OR 1=1", 2024),
        ("crop-supply", "05", current_decision_year() + 1),
        ("public-contracts", "00", 2024),
    ],
)
def test_unreviewed_queries_rejected(arguments):
    with pytest.raises(ContractViolation):
        recipe_request(*arguments)


def test_query_contains_only_fixed_aggregate_columns_and_bound():
    for r in RECIPES.values():
        q = dict(query_parameters(r, "05", 2024))
        assert q["$limit"] == "1001"
        assert "count(" in q["$select"]
        assert "nit" not in q["$select"] and "documento" not in q["$select"]


@pytest.mark.parametrize(
    ("recipe_id", "source_field", "dimension"),
    [
        ("procurement-methods", "modalidad_de_contratacion", "procurement_method"),
        ("procurement-sectors", "sector", "buyer_sector"),
    ],
)
def test_procurement_cuts_preserve_grain_completeness_and_privacy(
    recipe_id, source_field, dimension
):
    recipe = RECIPES[recipe_id]
    query = dict(query_parameters(recipe, "11", 2024))
    assert query["$group"] == source_field
    assert "Distrito Capital de Bogotá" in query["$where"]
    rows = normalize_rows(
        recipe,
        [
            {
                dimension: "Synthetic",
                "records": "3",
                "contracts": "2",
                "value_cop": "100",
                "value_count": "3",
            }
        ],
        2024,
    )
    assert rows[0]["kind"] == recipe_id
    assert rows[0]["value_cop"] is None
    assert rows[0]["warnings"] == ["DUPLICATE_OR_MISSING_CONTRACT_ID_VALUE_WITHHELD"]
