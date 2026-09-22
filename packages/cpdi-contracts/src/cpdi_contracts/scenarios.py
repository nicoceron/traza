"""Closed, deterministic business scenarios; never observations or forecasts.

Values are decimal strings on the wire. Source references describe the input
supplied by the customer: they do not authenticate a publisher. P20 resolves
trusted source observations separately. No microdata or statistical interval is
accepted by these contracts; household estimation remains source-gated.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, localcontext
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    field_serializer,
    field_validator,
    model_validator,
)

from cpdi_contracts.canonical import canonical_json_hash

Number = Annotated[Decimal, Field(ge=0, max_digits=24, decimal_places=8)]
Text = Annotated[str, Field(min_length=1, max_length=1000)]
Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,59}$")]
Unit = Literal[
    "m2",
    "surface_ratio",
    "coats",
    "m2_per_litre",
    "fraction",
    "rooms",
    "days",
    "kg_per_occupied_room_night",
    "money",
    "delivered_units",
]
Origin = Literal["customer_record", "assumption", "source_reference", "proxy"]


def decimal_text(value: Decimal) -> str:
    """One canonical representation independent of input trailing zeroes."""
    if value == 0:
        return "0"
    text = format(value, "f")
    return (text.rstrip("0").rstrip(".") if "." in text else text) or "0"


class ScenarioModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class ScenarioScope(ScenarioModel):
    question: Text
    geography: Annotated[str, Field(min_length=1, max_length=300)]
    universe: Text
    period_start: date
    period_end: date
    as_of: date

    @model_validator(mode="after")
    def dates(self) -> Self:
        if self.period_start > self.period_end:
            raise ValueError("SCENARIO_PERIOD_ORDER")
        return self


class ScenarioInput(ScenarioModel):
    value: Number
    unit: Unit
    origin: Origin
    explanation: Text
    locator: Text
    source_id: Text | None = None
    source_revision: Text | None = None
    valid_from: date
    valid_until: date
    geography: Text
    universe: Text

    @field_validator("value", mode="before")
    @classmethod
    def decimal_wire_value(cls, value: object) -> object:
        if not isinstance(value, (str, Decimal)) or (isinstance(value, str) and not value.strip()):
            raise ValueError("SCENARIO_DECIMAL_STRING_REQUIRED")
        return value

    @field_serializer("value")
    def serialize_value(self, value: Decimal) -> str:
        return decimal_text(value)

    @model_validator(mode="after")
    def provenance(self) -> Self:
        if self.valid_from > self.valid_until:
            raise ValueError("SCENARIO_INPUT_VALIDITY_ORDER")
        if self.origin in {"source_reference", "proxy"}:
            if not self.source_id or not self.source_revision:
                raise ValueError("SCENARIO_SOURCE_REVISION_REQUIRED")
        elif self.source_id is not None or self.source_revision is not None:
            raise ValueError("SCENARIO_SOURCE_REQUIRES_REFERENCE_OR_PROXY_ORIGIN")
        if self.unit == "fraction" and self.value > 1:
            raise ValueError("SCENARIO_FRACTION_OUT_OF_RANGE")
        if self.unit in {"coats", "rooms", "days"} and self.value != self.value.to_integral_value():
            raise ValueError("SCENARIO_INTEGER_UNIT_REQUIRED")
        return self


class SensitivityInput(ScenarioModel):
    input_key: Key
    low: Number
    high: Number

    @field_validator("low", "high", mode="before")
    @classmethod
    def decimal_wire_value(cls, value: object) -> object:
        if not isinstance(value, (str, Decimal)) or (isinstance(value, str) and not value.strip()):
            raise ValueError("SCENARIO_DECIMAL_STRING_REQUIRED")
        return value

    @field_serializer("low", "high")
    def serialize_value(self, value: Decimal) -> str:
        return decimal_text(value)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.low >= self.high:
            raise ValueError("SCENARIO_SENSITIVITY_ORDER")
        return self


PAINT_UNITS: dict[str, Unit] = {
    "area": "m2",
    "surface_ratio": "surface_ratio",
    "coats": "coats",
    "coverage": "m2_per_litre",
    "waste": "fraction",
}
LAUNDRY_UNITS: dict[str, Unit] = {
    "rooms": "rooms",
    "operating_days": "days",
    "occupancy": "fraction",
    "load": "kg_per_occupied_room_night",
}


class ScenarioBase(ScenarioModel):
    schema_version: Literal["scenario-input/1"] = "scenario-input/1"
    title: Annotated[str, Field(min_length=3, max_length=200)]
    scope: ScenarioScope
    inputs: dict[Key, ScenarioInput]
    sensitivity: Annotated[list[SensitivityInput], Field(max_length=10)] = []

    def all_inputs(self) -> dict[str, ScenarioInput]:
        return self.inputs

    def check_inputs(self, units: dict[str, Unit], positive: set[str]) -> None:
        if set(self.inputs) != set(units):
            raise ValueError("SCENARIO_REQUIRED_INPUTS_MISMATCH")
        for key, unit in units.items():
            item = self.inputs[key]
            if item.unit != unit:
                raise ValueError(f"SCENARIO_UNIT_MISMATCH:{key}")
            if key in positive and item.value <= 0:
                raise ValueError(f"SCENARIO_POSITIVE_INPUT_REQUIRED:{key}")
        for key, item in self.all_inputs().items():
            if not item.valid_from <= self.scope.as_of <= item.valid_until:
                raise ValueError(f"SCENARIO_INPUT_OUTSIDE_VALIDITY:{key}")
            if item.origin != "proxy" and (
                item.geography != self.scope.geography or item.universe != self.scope.universe
            ):
                raise ValueError(f"SCENARIO_SCOPE_MISMATCH_USE_EXPLICIT_PROXY:{key}")
        keys = [item.input_key for item in self.sensitivity]
        if len(keys) != len(set(keys)):
            raise ValueError("SCENARIO_DUPLICATE_SENSITIVITY")
        for item in self.sensitivity:
            if item.input_key not in self.all_inputs():
                raise ValueError("SCENARIO_SENSITIVITY_INPUT_UNKNOWN")
            if not item.low <= self.all_inputs()[item.input_key].value <= item.high:
                raise ValueError("SCENARIO_SENSITIVITY_MUST_CONTAIN_BASELINE")


class PaintScenario(ScenarioBase):
    template: Literal["paint"]
    area_basis: Literal["measured_existing_surface", "specified_construction_scope"]
    area_eligibility: Text

    @model_validator(mode="after")
    def paint(self) -> Self:
        self.check_inputs(PAINT_UNITS, {"area", "surface_ratio", "coats", "coverage"})
        return self


class LaundryScenario(ScenarioBase):
    template: Literal["laundry"]

    @model_validator(mode="after")
    def laundry(self) -> Self:
        self.check_inputs(LAUNDRY_UNITS, {"rooms", "operating_days", "load"})
        if (
            self.inputs["operating_days"].value
            > (self.scope.period_end - self.scope.period_start).days + 1
        ):
            raise ValueError("SCENARIO_OPERATING_DAYS_EXCEED_PERIOD")
        return self


class CostComponent(ScenarioModel):
    cost_id: Key
    kind: Literal["product", "freight", "handling", "tax"]
    amount: ScenarioInput
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    delivery_basis: Text
    tax_basis: Literal["excluded", "included", "not_applicable"]
    tax_code: Key | None = None
    applies_to: Annotated[list[Key], Field(max_length=20)] = []

    @model_validator(mode="after")
    def tax(self) -> Self:
        if self.amount.unit != "money":
            raise ValueError("SCENARIO_COST_REQUIRES_MONEY")
        if self.kind == "tax":
            if not self.tax_code or not self.applies_to or self.tax_basis != "not_applicable":
                raise ValueError("SCENARIO_EXPLICIT_TAX_SCOPE_REQUIRED")
            if len(set(self.applies_to)) != len(self.applies_to):
                raise ValueError("SCENARIO_DUPLICATE_TAX_SCOPE")
        elif self.tax_code is not None or self.applies_to:
            raise ValueError("SCENARIO_TAX_SCOPE_ONLY_ON_TAX")
        return self


class DeliveredCostScenario(ScenarioBase):
    template: Literal["delivered_cost"]
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    delivered_unit: Annotated[str, Field(min_length=1, max_length=80)]
    delivery_basis: Text
    costs: Annotated[list[CostComponent], Field(min_length=2, max_length=20)]

    def all_inputs(self) -> dict[str, ScenarioInput]:
        return {**self.inputs, **{cost.cost_id: cost.amount for cost in self.costs}}

    @model_validator(mode="after")
    def delivered(self) -> Self:
        ids = [cost.cost_id for cost in self.costs]
        if len(set(ids)) != len(ids) or set(ids) & set(self.inputs):
            raise ValueError("SCENARIO_DUPLICATE_COST")
        if not {"product", "freight"}.issubset({cost.kind for cost in self.costs}):
            raise ValueError("SCENARIO_PRODUCT_AND_FREIGHT_REQUIRED")
        self.check_inputs({"units": "delivered_units"}, {"units"})
        taxed: set[tuple[str, str]] = set()
        by_id = {cost.cost_id: cost for cost in self.costs}
        for cost in self.costs:
            if cost.currency != self.currency or cost.delivery_basis != self.delivery_basis:
                raise ValueError("SCENARIO_COST_CURRENCY_OR_DELIVERY_MISMATCH")
            if cost.kind == "tax":
                for target in cost.applies_to:
                    basis = by_id.get(target)
                    if basis is None or basis.kind == "tax" or basis.tax_basis != "excluded":
                        raise ValueError("SCENARIO_TAX_DOUBLE_COUNT_OR_INVALID_BASIS")
                    pair = (str(cost.tax_code), target)
                    if pair in taxed:
                        raise ValueError("SCENARIO_TAX_DOUBLE_COUNT_OR_INVALID_BASIS")
                    taxed.add(pair)
        for cost in self.costs:
            if cost.tax_basis == "excluded" and not any(
                target == cost.cost_id for _, target in taxed
            ):
                raise ValueError("SCENARIO_EXCLUDED_TAX_COMPONENT_REQUIRED")
        return self


ScenarioRequest = Annotated[
    PaintScenario | LaundryScenario | DeliveredCostScenario, Field(discriminator="template")
]
scenario_request_adapter = TypeAdapter(ScenarioRequest)


class SensitivityResult(ScenarioModel):
    input_key: Key
    low_input: str
    high_input: str
    low_result: str
    high_result: str
    interpretation: Literal["one_input_at_a_time_not_confidence_interval"] = (
        "one_input_at_a_time_not_confidence_interval"
    )


class ScenarioResult(ScenarioModel):
    schema_version: Literal["scenario-result/1"] = "scenario-result/1"
    evidence_class: Literal["scenario"] = "scenario"
    formula_version: Literal["paint/1", "laundry/1", "delivered_cost/1"]
    formula: str
    request: ScenarioRequest
    result: str
    unit: str
    currency: str | None
    precision: Literal["28 significant decimal digits; ROUND_HALF_EVEN"] = (
        "28 significant decimal digits; ROUND_HALF_EVEN"
    )
    sensitivity: list[SensitivityResult]
    limitations: list[str]
    input_sha256: str
    sha256: str

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.request) != self.input_sha256:
            raise ValueError("SCENARIO_INPUT_HASH_MISMATCH")
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("SCENARIO_RESULT_HASH_MISMATCH")
        return self


FORMULAS = {
    "paint": "area * surface_ratio * coats / coverage * (1 + waste)",
    "laundry": "rooms * operating_days * occupancy * load",
    "delivered_cost": "sum(eligible_total_cost_components) / units",
}


def _calculate(request: ScenarioRequest) -> Decimal:
    values = {key: item.value for key, item in request.inputs.items()}
    if request.template == "paint":
        return (
            values["area"]
            * values["surface_ratio"]
            * values["coats"]
            / values["coverage"]
            * (1 + values["waste"])
        )
    if request.template == "laundry":
        return values["rooms"] * values["operating_days"] * values["occupancy"] * values["load"]
    return sum((cost.amount.value for cost in request.costs), Decimal(0)) / values["units"]


def evaluate_scenario(request: ScenarioRequest) -> ScenarioResult:
    """Validate the complete request and calculate without I/O or shared state.

    Sensitivity endpoints re-enter the same domain validators. For instance a
    zero coverage endpoint, occupancy above one, or days beyond the period is
    rejected instead of yielding a plausible-looking chart.
    """
    request = scenario_request_adapter.validate_python(request.model_dump(mode="json"))
    with localcontext() as context:
        context.prec = 28
        context.rounding = "ROUND_HALF_EVEN"
        value = _calculate(request)
        sensitivity: list[SensitivityResult] = []
        for bounds in request.sensitivity:
            results: list[str] = []
            for endpoint in (bounds.low, bounds.high):
                changed = request.model_dump(mode="json")
                changed["sensitivity"] = []
                if bounds.input_key in changed["inputs"]:
                    changed["inputs"][bounds.input_key]["value"] = decimal_text(endpoint)
                else:
                    for cost in changed["costs"]:
                        if cost["cost_id"] == bounds.input_key:
                            cost["amount"]["value"] = decimal_text(endpoint)
                results.append(
                    decimal_text(_calculate(scenario_request_adapter.validate_python(changed)))
                )
            sensitivity.append(
                SensitivityResult(
                    input_key=bounds.input_key,
                    low_input=decimal_text(bounds.low),
                    high_input=decimal_text(bounds.high),
                    low_result=results[0],
                    high_result=results[1],
                )
            )
        unit = {"paint": "litres", "laundry": "kg"}.get(request.template)
        currency = None
        if isinstance(request, DeliveredCostScenario):
            unit = f"{request.currency}/{request.delivered_unit}"
            currency = request.currency
        payload = {
            "schema_version": "scenario-result/1",
            "evidence_class": "scenario",
            "formula_version": f"{request.template}/1",
            "formula": FORMULAS[request.template],
            "request": request.model_dump(mode="json"),
            "result": decimal_text(value),
            "unit": unit,
            "currency": currency,
            "precision": "28 significant decimal digits; ROUND_HALF_EVEN",
            "sensitivity": [item.model_dump(mode="json") for item in sensitivity],
            "limitations": [
                "Resultado condicionado a los datos y supuestos declarados; "
                "no es demanda observada ni pronóstico validado.",
                "Las referencias de origen suministradas no acreditan por sí solas "
                "autenticidad ni validación de la fuente.",
                "La sensibilidad cambia una entrada a la vez; "
                "no es un intervalo de confianza ni una probabilidad.",
                "No se convierten monedas, unidades, universos ni periodos de manera implícita.",
            ],
            "input_sha256": canonical_json_hash(request),
        }
        return ScenarioResult.model_validate({**payload, "sha256": canonical_json_hash(payload)})


HOUSEHOLD_GATE = {
    "template": "household_spending",
    "status": "unavailable_until_statistical_validation",
    "formula": "sum(household_weight * sum(eligible_harmonized_item_spending)) "
    "/ sum(eligible_household_weight)",
    "required_validation": [
        "accepted_source_revision_and_item_eligibility",
        "aggregate_items_to_household_before_weighting",
        "all_eligible_or_acquiring_household_denominator",
        "recall_period_harmonization",
        "survey_weights_strata_clusters_and_variance_method",
        "privacy_suppression_and_uncertainty",
    ],
}
