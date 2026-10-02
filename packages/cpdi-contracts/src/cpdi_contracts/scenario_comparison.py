"""Exact retained scenario comparison; equal units alone do not establish comparability."""

from decimal import Decimal, localcontext
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.scenarios import (
    ScenarioModel,
    ScenarioRequest,
    ScenarioResult,
    decimal_text,
    evaluate_scenario,
)

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Identifier = Annotated[str, Field(pattern=r"^[\w.:-]{1,160}$")]


class ScenarioSelector(ScenarioModel):
    revision: Annotated[int, Field(ge=1)]
    work_sha256: Digest
    evidence_id: Identifier
    evidence_sha256: Digest


class ScenarioEditPreview(ScenarioModel):
    baseline: ScenarioSelector
    scenario: ScenarioRequest


class ReviseScenario(ScenarioEditPreview):
    preview_sha256: Digest
    reviewed_input_keys: Annotated[list[str], Field(max_length=30)] = Field(default_factory=list)


class CompareRetainedScenarios(ScenarioModel):
    baseline: ScenarioSelector
    candidate: ScenarioSelector


class ScenarioDifference(ScenarioModel):
    schema_version: Literal["scenario-difference/1"] = "scenario-difference/1"
    baseline: ScenarioResult
    candidate: ScenarioResult
    comparable: bool
    reasons: list[str]
    changed_fields: list[str]
    review_input_keys: list[str]
    delta: str | None
    interpretation: Literal["candidate_minus_baseline_not_observed_change"] = (
        "candidate_minus_baseline_not_observed_change"
    )
    precision: Literal["28 significant decimal digits; ROUND_HALF_EVEN"] = (
        "28 significant decimal digits; ROUND_HALF_EVEN"
    )


def _changed(left, right, path=""):
    if isinstance(left, dict) and isinstance(right, dict):
        return [
            field
            for key in sorted(set(left) | set(right))
            for field in _changed(left.get(key), right.get(key), f"{path}.{key}".lstrip("."))
        ]
    return [path] if left != right else []


def compare_scenarios(baseline: ScenarioResult, candidate: ScenarioResult) -> ScenarioDifference:
    """Recompute both sides, withhold arithmetic for incompatible declared semantics."""
    for value in (baseline, candidate):
        if evaluate_scenario(value.request) != value:
            raise ValueError("SCENARIO_RECOMPUTATION_MISMATCH")
    left, right = baseline.request, candidate.request
    reasons = []
    if baseline.formula_version != candidate.formula_version:
        reasons.append("SCENARIO_FORMULA_DIFFERS")
    if (baseline.unit, baseline.currency) != (candidate.unit, candidate.currency):
        reasons.append("SCENARIO_UNIT_OR_CURRENCY_DIFFERS")
    for field in ("question", "geography", "universe", "period_start", "period_end", "as_of"):
        if getattr(left.scope, field) != getattr(right.scope, field):
            reasons.append("SCENARIO_" + field.upper() + "_DIFFERS")
    if left.template == right.template == "paint" and (
        left.area_basis != right.area_basis or left.area_eligibility != right.area_eligibility
    ):
        reasons.append("SCENARIO_AREA_SCOPE_DIFFERS")
    if left.template == right.template == "delivered_cost" and (
        left.delivered_unit != right.delivered_unit or left.delivery_basis != right.delivery_basis
    ):
        reasons.append("SCENARIO_DELIVERY_SCOPE_DIFFERS")
    delta = None
    if not reasons:
        with localcontext() as context:
            context.prec, context.rounding = 28, "ROUND_HALF_EVEN"
            delta = decimal_text(Decimal(candidate.result) - Decimal(baseline.result))
    return ScenarioDifference(
        baseline=baseline,
        candidate=candidate,
        comparable=not reasons,
        reasons=reasons,
        changed_fields=_changed(left.model_dump(mode="json"), right.model_dump(mode="json")),
        review_input_keys=sorted(
            key for key, value in right.all_inputs().items() if left.all_inputs().get(key) != value
        ),
        delta=delta,
    )


class ScenarioComparison(ScenarioModel):
    schema_version: Literal["retained-scenario-comparison/1"] = "retained-scenario-comparison/1"
    tenant_id: Identifier
    principal_id: Identifier
    case_id: Identifier
    baseline: ScenarioSelector
    candidate: ScenarioSelector | None
    difference: ScenarioDifference
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("SCENARIO_COMPARISON_HASH_MISMATCH")
        if (
            compare_scenarios(self.difference.baseline, self.difference.candidate)
            != self.difference
        ):
            raise ValueError("SCENARIO_COMPARISON_RECOMPUTATION_MISMATCH")
        return self
