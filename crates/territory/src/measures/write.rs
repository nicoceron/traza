//! How a figure of each unit is written for a person.

use rust_decimal::Decimal;
use traza_kit::fmt::{cop, cop_short, dec, float};

/// A figure with its unit, as a person would write it.
pub fn written(unit: &str, value: Decimal) -> String {
    match unit {
        "COP_1e9_current_prices" | "COP_1e9_chained_volume" => {
            format!("$ {} miles de millones", bare(unit, value))
        }
        "percentage_points" => points(value, 2),
        _ => bare(unit, value),
    }
}

/// A difference between two figures of the same unit. Rates differ in points.
pub fn difference(unit: &str, value: Decimal) -> String {
    let sign = if value.is_sign_negative() && !value.is_zero() { "-" } else { "" };
    let size = value.abs();
    let text = if unit.starts_with("percent") {
        points(size, if monthly(unit) { 2 } else { 1 })
    } else {
        written(unit, size)
    };
    // Which way a difference goes says little when it is too small to be written.
    if text.starts_with("menos") { text } else { format!("{sign}{text}") }
}

fn points(value: Decimal, places: u32) -> String {
    match dec(value, places).as_str() {
        "0" if !value.is_zero() => {
            format!("menos de {} puntos", dec(Decimal::new(1, places), places))
        }
        "1" => "1 punto".into(),
        text => format!("{text} puntos"),
    }
}

/// Changes in prices are published with two decimals and a month moves them little.
fn monthly(unit: &str) -> bool {
    matches!(unit, "percent_month_over_month" | "percent_twelve_month" | "percent_year_to_date")
}

/// A figure whose unit is already in the heading of its column or chart.
pub fn bare(unit: &str, value: Decimal) -> String {
    let few = value.abs() < Decimal::ONE_HUNDRED;
    // Something that exists is never written as zero.
    let tiny = !value.is_zero() && dec(value, 1) == "0";
    match unit {
        "percent_share" if tiny => "menos de 0,1 %".into(),
        "COP_1e9_current_prices" | "COP_1e9_chained_volume" => dec(value, u32::from(few)),
        "COP_per_person_current_prices" => cop(value),
        "coefficient_0_1" => dec(value, 3),
        "percentage_points" => dec(value, 2),
        unit if monthly(unit) => format!("{} %", dec(value, 2)),
        unit if unit.starts_with("percent") => {
            format!("{} %", dec(value, if tiny { 2 } else { 1 }))
        }
        "projected_people" | "economic_units" | "matched_markets" => dec(value, 0),
        _ => dec(value, 1),
    }
}

/// [`bare`] for the numbers of a chart.
pub fn writer(unit: &str) -> impl Fn(f64) -> String {
    move |value| Decimal::from_f64_retain(value).map_or_else(String::new, |value| bare(unit, value))
}

/// How a chart writes its values, and in what they are when they are shortened to fit.
pub fn scaled(unit: &str) -> (Option<&'static str>, impl Fn(f64) -> String) {
    let big = matches!(unit, "COP_per_person_current_prices" | "projected_people");
    let words = big.then(|| brief_unit(unit));
    (words, move |value| if big { brief(unit, value) } else { writer(unit)(value) })
}

/// A figure short enough for the legend of a map. [`brief_unit`] says in what it is.
pub fn brief(unit: &str, value: f64) -> String {
    match unit {
        "COP_per_person_current_prices" => float(value / 1_000_000.0, 1),
        "projected_people" | "economic_units" => float(value / 1_000.0, 0),
        _ => writer(unit)(value),
    }
}

pub fn brief_unit(unit: &str) -> &'static str {
    match unit {
        "COP_per_person_current_prices" => "Millones de pesos por persona",
        "projected_people" => "Miles de habitantes",
        "economic_units" => "Miles de unidades",
        _ => unit_words(unit),
    }
}

/// Words for the unit of a column or a chart.
pub fn unit_words(unit: &str) -> &'static str {
    match unit {
        "COP_1e9_current_prices" => "Miles de millones de pesos de cada año",
        "COP_1e9_chained_volume" => "Miles de millones de pesos, sin el alza de precios",
        "COP_per_person_current_prices" => "Pesos de cada año por persona",
        "coefficient_0_1" => "De 0 (igualdad) a 1 (desigualdad total)",
        "economic_units" => "Unidades económicas",
        "economic_units_per_1000_projected_people" => "Por cada 1.000 habitantes",
        "projected_people" => "Habitantes proyectados",
        "percent_real_growth" => "Porcentaje frente al año anterior",
        "percent_population" => "Porcentaje de la población",
        "percent_share" => "Porcentaje",
        "percent_month_over_month" => "Porcentaje frente al mes anterior",
        "percent_twelve_month" => "Porcentaje frente al mismo mes del año anterior",
        "percent_year_to_date" => "Porcentaje en lo corrido del año",
        "percent_weight" => "Porcentaje de la canasta",
        "percentage_points" => "Puntos porcentuales",
        "percent_median_matched_market_change" => "Porcentaje frente al mes anterior",
        "matched_markets" => "Plazas de mercado",
        _ => "Porcentaje",
    }
}

/// `Alimentos Y Bebidas No Alcohólicas` as a person would write it.
pub fn sentence(text: &str) -> String {
    let lower = text.trim().to_lowercase();
    let mut letters = lower.chars();
    letters.next().map(|first| first.to_uppercase().chain(letters).collect()).unwrap_or_default()
}

/// A survey estimate with its unit.
pub fn estimate(unit: &str, value: f64) -> String {
    let thousands = || Decimal::from_f64_retain(value).map(|value| value * Decimal::ONE_THOUSAND);
    match unit {
        "percent" => format!("{} %", float(value, 1)),
        "minutes_per_participant_day" => {
            let minutes = value.round() as i64;
            match (minutes / 60, minutes % 60) {
                (0, minutes) => format!("{minutes} min"),
                (hours, 0) => format!("{hours} h"),
                (hours, minutes) => format!("{hours} h {minutes} min"),
            }
        }
        "thousand_COP_per_acquiring_household_month" => thousands().map_or_else(String::new, cop),
        "COP_per_person_day" => format!("$ {}", float(value, 0)),
        "thousand_COP_nominal_annual" => thousands().map_or_else(String::new, cop_short),
        "books_per_person" => float(value, 1),
        _ => float(value, 0),
    }
}

/// Words for the unit of a survey estimate.
pub fn estimate_unit(unit: &str) -> &'static str {
    match unit {
        "percent" => "Porcentaje",
        "minutes_per_participant_day" => "Tiempo al día de quienes hacen la actividad",
        "thousand_COP_per_acquiring_household_month" => {
            "Pesos al mes por hogar que compra en esa categoría"
        }
        "COP_per_person_day" => "Pesos al día por persona",
        "thousand_COP_nominal_annual" => "Pesos del año",
        "books_per_person" => "Libros por persona",
        "estimated_microbusinesses" => "Micronegocios",
        "estimated_persons_occupied" => "Personas ocupadas",
        _ => "",
    }
}
