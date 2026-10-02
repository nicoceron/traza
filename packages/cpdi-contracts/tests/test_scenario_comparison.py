from copy import deepcopy
from decimal import localcontext

import pytest
from test_scenarios import delivered, evaluate, laundry, paint

from cpdi_contracts.scenario_comparison import compare_scenarios


@pytest.mark.parametrize("factory", [paint, laundry, delivered])
def test_comparison_recomputes_decimal_and_keeps_both_declared_origins(factory):
    request = factory()
    baseline = evaluate(request)
    key = next(iter(request["inputs"]))
    request["inputs"][key]["value"] = "20"
    candidate = evaluate(request)
    with localcontext() as context:
        context.prec = 2
        result = compare_scenarios(baseline, candidate)
    assert result.comparable and result.delta is not None
    assert result.baseline == baseline and result.candidate == candidate
    assert result.changed_fields == [f"inputs.{key}.value"]
    assert result.interpretation == "candidate_minus_baseline_not_observed_change"


@pytest.mark.parametrize(
    "field", ["question", "geography", "universe", "period_start", "period_end", "as_of"]
)
def test_scope_incompatibility_withholds_difference(field):
    request = paint()
    baseline = evaluate(request)
    replacement = (
        "2026-01-16"
        if field == "as_of"
        else "2026-01-02"
        if field == "period_start"
        else "2026-01-30"
        if field == "period_end"
        else "Different declared scope"
    )
    request["scope"][field] = replacement
    if field in {"geography", "universe"}:
        for item in request["inputs"].values():
            item[field] = replacement
    result = compare_scenarios(baseline, evaluate(request))
    assert not result.comparable and result.delta is None
    assert "SCENARIO_" + field.upper() + "_DIFFERS" in result.reasons


def test_exact_area_delivery_unit_currency_and_formula_bases():
    for field in ("area_basis", "area_eligibility"):
        request = paint()
        baseline = evaluate(request)
        request[field] = (
            "specified_construction_scope" if field == "area_basis" else "Another stage"
        )
        assert compare_scenarios(baseline, evaluate(request)).reasons == [
            "SCENARIO_AREA_SCOPE_DIFFERS"
        ]
    request = delivered()
    baseline = evaluate(request)
    request["currency"] = "USD"
    for item in request["costs"]:
        item["currency"] = "USD"
    result = compare_scenarios(baseline, evaluate(request))
    assert not result.comparable and result.delta is None
    request = delivered()
    request["delivered_unit"] = "another package"
    assert (
        "SCENARIO_DELIVERY_SCOPE_DIFFERS" in compare_scenarios(baseline, evaluate(request)).reasons
    )
    assert (
        "SCENARIO_FORMULA_DIFFERS"
        in compare_scenarios(evaluate(paint()), evaluate(laundry())).reasons
    )


def test_rehashed_but_incorrect_result_is_not_a_trusted_comparison():
    baseline = evaluate(paint())
    modified = baseline.model_copy(update={"result": "999"})
    with pytest.raises(ValueError, match="RECOMPUTATION"):
        compare_scenarios(baseline, modified)
    request = deepcopy(paint())
    request["inputs"]["coverage"]["value"] = "3"
    result = compare_scenarios(baseline, evaluate(request))
    assert result.delta == "102.6666666666666666666666666"
