"""Isolated mathematical fixtures, never production observations."""

from copy import deepcopy
from decimal import localcontext

import pytest
from pydantic import ValidationError

from cpdi_contracts.canonical import canonical_json_hash
from cpdi_contracts.scenarios import (
    HOUSEHOLD_GATE,
    ScenarioResult,
    evaluate_scenario,
    scenario_request_adapter,
)


def input_value(value, unit):
    return {
        "value": value,
        "unit": unit,
        "origin": "assumption",
        "explanation": "Isolated test input",
        "locator": "Isolated test assumption record",
        "source_id": None,
        "source_revision": None,
        "valid_from": "2026-01-01",
        "valid_until": "2026-12-31",
        "geography": "Test scope",
        "universe": "Test universe",
    }


def base(template):
    return {
        "schema_version": "scenario-input/1",
        "template": template,
        "title": "Isolated scenario",
        "scope": {
            "question": "Test question",
            "geography": "Test scope",
            "universe": "Test universe",
            "period_start": "2026-01-01",
            "period_end": "2026-01-31",
            "as_of": "2026-01-15",
        },
        "sensitivity": [],
    }


def paint():
    return {
        **base("paint"),
        "area_basis": "measured_existing_surface",
        "area_eligibility": "Test measured area only, excluding unrelated permit totals",
        "inputs": {
            key: input_value(value, unit)
            for key, value, unit in [
                ("area", "100", "m2"),
                ("surface_ratio", "2", "surface_ratio"),
                ("coats", "2", "coats"),
                ("coverage", "10", "m2_per_litre"),
                ("waste", "0.1", "fraction"),
            ]
        },
    }


def laundry():
    return {
        **base("laundry"),
        "inputs": {
            key: input_value(value, unit)
            for key, value, unit in [
                ("rooms", "10", "rooms"),
                ("operating_days", "30", "days"),
                ("occupancy", "0.5", "fraction"),
                ("load", "3", "kg_per_occupied_room_night"),
            ]
        },
    }


def cost(cost_id, kind, value, *, tax_basis="excluded", **kwargs):
    return {
        "cost_id": cost_id,
        "kind": kind,
        "amount": input_value(value, "money"),
        "currency": "COP",
        "delivery_basis": "Test delivery scope",
        "tax_basis": tax_basis,
        "tax_code": None,
        "applies_to": [],
        **kwargs,
    }


def delivered():
    return {
        **base("delivered_cost"),
        "inputs": {"units": input_value("10", "delivered_units")},
        "currency": "COP",
        "delivered_unit": "kg",
        "delivery_basis": "Test delivery scope",
        "costs": [
            cost("product", "product", "100"),
            cost("freight", "freight", "20", tax_basis="not_applicable"),
            cost("handling", "handling", "5", tax_basis="not_applicable"),
            cost(
                "vat",
                "tax",
                "19",
                tax_basis="not_applicable",
                tax_code="vat",
                applies_to=["product"],
            ),
        ],
    }


def evaluate(request):
    return evaluate_scenario(scenario_request_adapter.validate_python(request))


@pytest.mark.parametrize(
    ("factory", "result", "unit"),
    [
        (paint, "44", "litres"),
        (laundry, "450", "kg"),
        (delivered, "14.4", "COP/kg"),
    ],
)
def test_closed_formulas_and_verifiable_decimal_output(factory, result, unit):
    calculated = evaluate(factory())
    assert calculated.result == result
    assert calculated.unit == unit
    assert calculated.evidence_class == "scenario"
    assert calculated.input_sha256 == canonical_json_hash(calculated.request)
    assert ScenarioResult.model_validate_json(calculated.model_dump_json()) == calculated


def test_canonicalization_is_independent_of_decimal_context_and_trailing_zeroes():
    first = paint()
    second = deepcopy(first)
    second["inputs"]["area"]["value"] = "100.000"
    second["inputs"]["waste"]["value"] = "0.1000"
    with localcontext() as context:
        context.prec = 2
        result = evaluate(second)
    assert evaluate(first) == result
    first["inputs"]["coverage"]["value"] = "3"
    assert evaluate(first).result == "146.6666666666666666666666666"


@pytest.mark.parametrize("value", ["", " ", None, "NaN", "Infinity", "-1", 5, 0.1])
def test_missing_nonfinite_negative_and_binary_float_inputs_rejected(value):
    request = paint()
    request["inputs"]["area"]["value"] = value
    with pytest.raises(ValidationError):
        evaluate(request)


@pytest.mark.parametrize(("key", "value"), [("coverage", "0"), ("coats", "1.5"), ("waste", "1.1")])
def test_invalid_dimensions_rejected(key, value):
    request = paint()
    request["inputs"][key]["value"] = value
    with pytest.raises(ValidationError):
        evaluate(request)


def test_wrong_unit_extra_and_missing_inputs_rejected():
    request = paint()
    request["inputs"]["area"]["unit"] = "money"
    with pytest.raises(ValidationError, match="UNIT_MISMATCH"):
        evaluate(request)
    request = paint()
    del request["inputs"]["area"]
    with pytest.raises(ValidationError, match="REQUIRED_INPUTS"):
        evaluate(request)
    request = paint()
    request["inputs"]["unknown"] = input_value("1", "fraction")
    with pytest.raises(ValidationError, match="REQUIRED_INPUTS"):
        evaluate(request)


def test_reference_validity_and_geography_require_explicit_proxy():
    request = laundry()
    occupancy = request["inputs"]["occupancy"]
    occupancy.update(
        origin="source_reference", source_id="test-source", source_revision="test-release"
    )
    occupancy["geography"] = "Different region"
    with pytest.raises(ValidationError, match="SCOPE_MISMATCH"):
        evaluate(request)
    occupancy["origin"] = "proxy"
    assert evaluate(request).request.inputs["occupancy"].origin == "proxy"
    occupancy["source_revision"] = None
    with pytest.raises(ValidationError, match="SOURCE_REVISION_REQUIRED"):
        evaluate(request)
    occupancy["source_revision"] = "test-release"
    occupancy["valid_until"] = "2026-01-14"
    with pytest.raises(ValidationError, match="OUTSIDE_VALIDITY"):
        evaluate(request)


def test_laundry_days_cannot_exceed_period_and_zero_occupancy_is_explicit():
    request = laundry()
    request["inputs"]["operating_days"]["value"] = "32"
    with pytest.raises(ValidationError, match="EXCEED_PERIOD"):
        evaluate(request)
    request["inputs"]["operating_days"]["value"] = "30"
    request["inputs"]["occupancy"]["value"] = "0"
    assert evaluate(request).result == "0"


def test_sensitivity_preserves_baseline_and_exposes_inverse_effect():
    request = paint()
    request["sensitivity"] = [{"input_key": "coverage", "low": "5", "high": "20"}]
    result = evaluate(request)
    assert result.result == "44"
    assert result.sensitivity[0].low_result == "88"
    assert result.sensitivity[0].high_result == "22"
    assert result.sensitivity[0].interpretation == "one_input_at_a_time_not_confidence_interval"
    request["sensitivity"][0]["low"] = "0"
    with pytest.raises(ValidationError, match="POSITIVE_INPUT"):
        evaluate(request)


@pytest.mark.parametrize(
    "sensitivity",
    [
        [{"input_key": "unknown", "low": "1", "high": "2"}],
        [{"input_key": "area", "low": "1", "high": "2"}],
        [{"input_key": "area", "low": "200", "high": "100"}],
        [{"input_key": "area", "low": "50", "high": "150"}] * 2,
        [{"input_key": "waste", "low": "0", "high": "2"}],
    ],
)
def test_sensitivity_cannot_skip_domain_checks(sensitivity):
    request = paint()
    request["sensitivity"] = sensitivity
    with pytest.raises(ValidationError):
        evaluate(request)


def test_delivered_cost_currency_delivery_and_tax_double_count_protection():
    for field, value in [("currency", "USD"), ("delivery_basis", "Different delivery")]:
        request = delivered()
        request["costs"][1][field] = value
        with pytest.raises(ValidationError, match="CURRENCY_OR_DELIVERY"):
            evaluate(request)
    request = delivered()
    request["costs"][0]["tax_basis"] = "included"
    with pytest.raises(ValidationError, match="TAX_DOUBLE_COUNT"):
        evaluate(request)
    request = delivered()
    request["costs"].append(
        cost(
            "vat_duplicate",
            "tax",
            "19",
            tax_basis="not_applicable",
            tax_code="vat",
            applies_to=["product"],
        )
    )
    with pytest.raises(ValidationError, match="TAX_DOUBLE_COUNT"):
        evaluate(request)
    request = delivered()
    request["costs"][-1]["applies_to"] = ["vat"]
    with pytest.raises(ValidationError, match="TAX_DOUBLE_COUNT"):
        evaluate(request)


def test_delivered_cost_sensitivity_uses_compatible_total_cost():
    request = delivered()
    request["sensitivity"] = [{"input_key": "freight", "low": "10", "high": "30"}]
    result = evaluate(request)
    assert result.sensitivity[0].low_result == "13.4"
    assert result.sensitivity[0].high_result == "15.4"


def test_result_hash_rejects_altered_scope_or_result():
    result = evaluate(paint()).model_dump(mode="json")
    result["result"] = "999"
    with pytest.raises(ValidationError, match="RESULT_HASH"):
        ScenarioResult.model_validate(result)
    result = evaluate(paint()).model_dump(mode="json")
    result["request"]["scope"]["question"] = "Changed question"
    with pytest.raises(ValidationError, match="INPUT_HASH"):
        ScenarioResult.model_validate(result)


def test_household_microdata_cannot_self_approve_or_execute():
    assert "aggregate_items_to_household_before_weighting" in HOUSEHOLD_GATE["required_validation"]
    assert HOUSEHOLD_GATE["status"] == "unavailable_until_statistical_validation"
    with pytest.raises(ValidationError, match="union_tag_invalid"):
        scenario_request_adapter.validate_python(
            {**base("household_spending"), "validated": True, "inputs": {}}
        )
