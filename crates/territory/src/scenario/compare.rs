//! Two scenarios side by side. The same unit is not enough to subtract them: both must ask the
//! same thing about the same place, group and period.

use serde::{Deserialize, Serialize};
use serde_json::Value;
use traza_kit::{Result, choice};

use super::{Evaluation, Exact, Template};

choice! {
    /// Why two scenarios cannot be subtracted.
    pub enum Reason {
        Formula = "SCENARIO_FORMULA_DIFFERS" => "Usan fórmulas distintas.",
        Unit = "SCENARIO_UNIT_OR_CURRENCY_DIFFERS" => "El resultado está en otra unidad o moneda.",
        Question = "SCENARIO_QUESTION_DIFFERS" => "Responden preguntas distintas.",
        Geography = "SCENARIO_GEOGRAPHY_DIFFERS" => "Hablan de lugares distintos.",
        Universe = "SCENARIO_UNIVERSE_DIFFERS" => "No cuentan lo mismo.",
        Start = "SCENARIO_PERIOD_START_DIFFERS" => "Empiezan en fechas distintas.",
        End = "SCENARIO_PERIOD_END_DIFFERS" => "Terminan en fechas distintas.",
        AsOf = "SCENARIO_AS_OF_DIFFERS" => "Usan datos con fechas de corte distintas.",
        Area = "SCENARIO_AREA_SCOPE_DIFFERS" => "No miden la misma parte del área.",
        Delivery = "SCENARIO_DELIVERY_SCOPE_DIFFERS" => "La unidad o la entrega son distintas.",
    }
}

/// A candidate beside a baseline, both calculated again.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Difference {
    pub schema_version: String,
    pub baseline: Evaluation,
    pub candidate: Evaluation,
    pub comparable: bool,
    pub reasons: Vec<Reason>,
    /// Every field of the request that is not the same, by its path.
    pub changed_fields: Vec<String>,
    /// Inputs that differ and whose origin a person has to confirm before saving.
    pub review_input_keys: Vec<String>,
    /// Candidate minus baseline. `None` when they are not comparable.
    pub delta: Option<String>,
    pub interpretation: String,
    pub precision: String,
}

pub fn difference(baseline: &Evaluation, candidate: &Evaluation) -> Result<Difference> {
    let reasons = reasons(baseline, candidate);
    let delta = match (baseline.result.parse::<Exact>(), candidate.result.parse::<Exact>()) {
        (Ok(before), Ok(after)) if reasons.is_empty() => {
            let sign = if after < before { "-" } else { "" };
            Some(format!("{sign}{}", after.distance(before)))
        }
        _ => None,
    };
    let mut changed_fields = Vec::new();
    let (left, right) = (&baseline.request, &candidate.request);
    changes(&serde_json::to_value(left)?, &serde_json::to_value(right)?, "", &mut changed_fields);
    let mut review: Vec<String> = right
        .all_inputs()
        .filter(|(key, _, input)| left.input(key) != Some(*input))
        .map(|(key, ..)| key.to_owned())
        .collect();
    review.sort();
    Ok(Difference {
        schema_version: "scenario-difference/1".into(),
        baseline: baseline.clone(),
        candidate: candidate.clone(),
        comparable: reasons.is_empty(),
        reasons,
        changed_fields,
        review_input_keys: review,
        delta,
        interpretation: "candidate_minus_baseline_not_observed_change".into(),
        precision: baseline.precision.clone(),
    })
}

fn reasons(baseline: &Evaluation, candidate: &Evaluation) -> Vec<Reason> {
    let (left, right) = (&baseline.request, &candidate.request);
    let (here, there) = (&left.scope, &right.scope);
    let both = |template| left.template == template && right.template == template;
    let same_area =
        left.area_basis == right.area_basis && left.area_eligibility == right.area_eligibility;
    let same_delivery =
        left.delivered_unit == right.delivered_unit && left.delivery_basis == right.delivery_basis;
    [
        (Reason::Formula, baseline.formula_version == candidate.formula_version),
        (Reason::Unit, baseline.unit == candidate.unit && baseline.currency == candidate.currency),
        (Reason::Question, here.question == there.question),
        (Reason::Geography, here.geography == there.geography),
        (Reason::Universe, here.universe == there.universe),
        (Reason::Start, here.period_start == there.period_start),
        (Reason::End, here.period_end == there.period_end),
        (Reason::AsOf, here.as_of == there.as_of),
        (Reason::Area, !both(Template::Paint) || same_area),
        (Reason::Delivery, !both(Template::DeliveredCost) || same_delivery),
    ]
    .into_iter()
    .filter(|(_, same)| !same)
    .map(|(reason, _)| reason)
    .collect()
}

/// Lists are compared whole, because their order says something.
fn changes(left: &Value, right: &Value, at: &str, found: &mut Vec<String>) {
    let (Value::Object(before), Value::Object(after)) = (left, right) else {
        if left != right {
            found.push(at.to_owned());
        }
        return;
    };
    let keys: std::collections::BTreeSet<&String> = before.keys().chain(after.keys()).collect();
    for key in keys {
        let at = if at.is_empty() { key.clone() } else { format!("{at}.{key}") };
        let side = |map: &serde_json::Map<String, Value>| map.get(key).cloned().unwrap_or_default();
        changes(&side(before), &side(after), &at, found);
    }
}
