//! Calculates a scenario and how much its result moves when one number changes.

use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_kit::{Check, Digest, List, Result, Rule, canon, digest};

use super::{
    exact::{Amount, Exact},
    model::{Scenario, Template},
};

const PRECISION: &str = "28 significant decimal digits; ROUND_HALF_EVEN";

/// Limits of every result. Their text is part of its digest.
const LIMITS: [&str; 4] = [
    "Resultado condicionado a los datos y supuestos declarados; \
     no es demanda observada ni pronóstico validado.",
    "Las referencias de origen suministradas no acreditan por sí solas \
     autenticidad ni validación de la fuente.",
    "La sensibilidad cambia una entrada a la vez; \
     no es un intervalo de confianza ni una probabilidad.",
    "No se convierten monedas, unidades, universos ni periodos de manera implícita.",
];

/// The result when one input takes its least and its greatest value and the rest stay put.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Swing {
    pub input_key: String,
    pub low_input: String,
    pub high_input: String,
    pub low_result: String,
    pub high_result: String,
    pub interpretation: String,
}

/// A calculated scenario, exactly as it is saved in a case.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Evaluation {
    pub schema_version: String,
    pub evidence_class: String,
    pub formula_version: String,
    pub formula: String,
    pub request: Scenario,
    pub result: String,
    pub unit: String,
    pub currency: Option<String>,
    pub precision: String,
    pub sensitivity: Vec<Swing>,
    pub limitations: Vec<String>,
    pub input_sha256: Digest,
    pub sha256: Digest,
}

/// Checks the whole request and calculates it. The ends of every range pass the same checks,
/// so an occupancy above one or a coverage of zero is refused instead of drawn.
pub fn evaluate(request: &Scenario) -> Result<Evaluation> {
    request.check()?;
    let result = calculate(request)?;
    let sensitivity = (0..request.sensitivity.len())
        .map(|index| swing(request, index))
        .collect::<Result<Vec<_>, Rule>>()?;
    let currency = request.currency.as_ref();
    let unit = match (request.template, currency, &request.delivered_unit) {
        (Template::Paint, ..) => "litres".to_owned(),
        (Template::DeliveredCost, Some(currency), Some(unit)) => format!("{currency}/{unit}"),
        _ => "kg".to_owned(),
    };
    let (sealed, _) = canon::seal(
        json!({
            "schema_version": super::RESULT,
            "evidence_class": "scenario",
            "formula_version": format!("{}/1", request.template),
            "formula": formula(request.template),
            "request": request,
            "result": result.to_string(),
            "unit": unit,
            "currency": currency,
            "precision": PRECISION,
            "sensitivity": sensitivity,
            "limitations": LIMITS,
            "input_sha256": digest(request),
        }),
        "sha256",
    );
    Ok(serde_json::from_value(sealed)?)
}

/// The formula as saved evidence writes it.
fn formula(template: Template) -> &'static str {
    match template {
        Template::Paint => "area * surface_ratio * coats / coverage * (1 + waste)",
        Template::Laundry => "rooms * operating_days * occupancy * load",
        Template::DeliveredCost => "sum(eligible_total_cost_components) / units",
    }
}

fn swing(request: &Scenario, index: usize) -> Result<Swing, Rule> {
    let bounds = &request.sensitivity[index];
    let at = |value: Amount, end: &str| {
        let mut changed = request.clone();
        changed.sensitivity = List::default();
        changed.set(&bounds.input_key, value);
        changed
            .check()
            .and_then(|()| calculate(&changed))
            .map_err(|rule| Rule::on(rule.code, format!("sensitivity[{index}].{end}")))
    };
    Ok(Swing {
        input_key: bounds.input_key.to_string(),
        low_input: bounds.low.to_string(),
        high_input: bounds.high.to_string(),
        low_result: at(bounds.low, "low")?.to_string(),
        high_result: at(bounds.high, "high")?.to_string(),
        interpretation: "one_input_at_a_time_not_confidence_interval".into(),
    })
}

fn calculate(request: &Scenario) -> Result<Exact, Rule> {
    let field = |key: &str| format!("inputs.{key}.value");
    let value = |key: &str| {
        let input = request.inputs.get(key).map(|input| input.value.get());
        input.ok_or_else(|| Rule::on("FIELD_REQUIRED", field(key)))
    };
    let divide = |total: Exact, key: &str| {
        let divided = total.over(value(key)?);
        divided.ok_or_else(|| Rule::on("SCENARIO_POSITIVE_INPUT_REQUIRED", field(key)))
    };
    match request.template {
        Template::Paint => {
            let surface = value("area")?.times(value("surface_ratio")?).times(value("coats")?);
            Ok(divide(surface, "coverage")?.times(Exact::ONE.plus(value("waste")?)))
        }
        Template::Laundry => {
            let nights = value("rooms")?.times(value("operating_days")?);
            Ok(nights.times(value("occupancy")?).times(value("load")?))
        }
        Template::DeliveredCost => {
            let costs = request.costs().iter().map(|cost| cost.amount.value.get());
            divide(costs.fold(Exact::ZERO, Exact::plus), "units")
        }
    }
}
