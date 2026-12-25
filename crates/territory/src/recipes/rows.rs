//! From the grouped answer of a source to rows that can be trusted, or a refusal.

use std::collections::{HashMap, HashSet};

use serde_json::{Map, Value};
use traza_kit::{Error, Result};
use traza_net::lake::{Rec, Rows};

use super::{Comparison, MAX_GROUPS, Recipe, Row, Standing, Subject};

/// Counts that a source always returns, even when they are zero.
const COUNTS: [&str; 3] = ["records", "contracts", "registrations"];
/// Largest whole number that JSON clients keep exact.
const MAX_COUNT: f64 = 9_007_199_254_740_991.0;

fn refused(code: &'static str) -> Error {
    Error::invalid(
        code,
        "La fuente respondió algo distinto de lo que Traza revisó. No se usó su respuesta.",
    )
}

pub fn rows(recipe: &Recipe, answer: &Rows, year: i32) -> Result<Vec<Row>> {
    if answer.rows.len() > MAX_GROUPS {
        return Err(refused("DECISION_GROUP_BOUND_EXCEEDED"));
    }
    let mut seen = HashSet::new();
    let mut rows = Vec::new();
    for found in answer {
        let row = row(recipe, found, year)?;
        let group: Vec<Option<String>> =
            recipe.dimensions().map(|name| row.label(name).map(str::to_owned)).collect();
        if !seen.insert(group) {
            return Err(refused("DECISION_DUPLICATE_GRAIN"));
        }
        rows.push(row);
    }
    Ok(rows)
}

fn row(recipe: &Recipe, found: &Rec, year: i32) -> Result<Row> {
    let mut values = Map::new();
    let known = |name: &str| {
        recipe.dimensions().any(|dimension| dimension == name)
            || recipe.numbers().contains(&name)
            || recipe.completeness().iter().any(|(count, _)| *count == name)
    };
    if !found.map().keys().all(|name| known(name)) {
        return Err(refused("DECISION_PROJECTION_SCHEMA_CHANGED"));
    }
    for name in recipe.dimensions() {
        let label = match found.raw(name) {
            None | Some(Value::Null) => Value::Null,
            Some(Value::String(text)) if text.chars().count() <= 300 => text.clone().into(),
            _ => return Err(refused("DECISION_DIMENSION_INVALID")),
        };
        values.insert(name.into(), label);
    }
    for name in recipe.numbers() {
        values.insert((*name).into(), number(found, name)?);
    }
    let count = |values: &Map<String, Value>, name: &str| values.get(name).and_then(Value::as_u64);
    let records = count(&values, "records").unwrap_or_default();
    let distinct =
        ["contracts", "registrations"].into_iter().filter_map(|name| count(&values, name));
    if distinct.max().is_some_and(|distinct| distinct > records) {
        return Err(refused("DECISION_DISTINCT_COUNT_INVALID"));
    }
    let mut warnings = Vec::new();
    for (counted, sum) in recipe.completeness() {
        let filled = found.integer(counted).and_then(|count| u64::try_from(count).ok());
        let filled = filled
            .filter(|filled| *filled <= records)
            .ok_or_else(|| refused("DECISION_COMPLETENESS_COUNT_INVALID"))?;
        values.insert((*counted).into(), filled.into());
        if filled != records {
            values.insert((*sum).into(), Value::Null);
            warnings.push(format!("INCOMPLETE_{}_WITHHELD", sum.to_uppercase()));
        }
    }
    if recipe.subject == Subject::Contracts && count(&values, "contracts") != Some(records) {
        values.insert("value_cop".into(), Value::Null);
        warnings.push("DUPLICATE_OR_MISSING_CONTRACT_ID_VALUE_WITHHELD".into());
    }
    if recipe.subject == Subject::Crops {
        if matches!(year, 2021 | 2022) {
            warnings.push("EVA_2022_METHODOLOGY_BREAK".into());
        }
        let figure = |name: &str| values.get(name).and_then(Value::as_f64);
        let area = figure("harvested_hectares").filter(|area| *area > 0.0);
        let harvest = area.and_then(|area| Some(figure("production_tonnes")? / area));
        values.insert("yield_t_ha".into(), harvest.into());
    }
    values.remove("records");
    Ok(Row { kind: recipe.id.into(), year, records, warnings, values })
}

/// A figure of the answer. Only a sum may be missing.
fn number(found: &Rec, name: &str) -> Result<Value> {
    let counted = COUNTS.contains(&name);
    if !counted && found.raw(name).is_none_or(Value::is_null) {
        return Ok(Value::Null);
    }
    let text = match found.raw(name) {
        Some(Value::String(text)) => text.trim().to_owned(),
        Some(Value::Number(number)) => number.to_string(),
        _ => return Err(refused("DECISION_NUMBER_INVALID")),
    };
    let number = text.parse::<f64>().ok().filter(|number| number.is_finite() && *number >= 0.0);
    let number = number.ok_or_else(|| refused("DECISION_NUMBER_INVALID"))?;
    if !counted {
        return Ok(number.into());
    }
    if number.fract() != 0.0 || number > MAX_COUNT {
        return Err(refused("DECISION_COUNT_INVALID"));
    }
    Ok((number as u64).into())
}

/// Every group of the year beside the same group of the year before. Registrations by year are
/// different groups of businesses, so they are never compared.
pub fn comparisons(recipe: &Recipe, rows: &[Row], year: i32) -> Vec<Comparison> {
    if recipe.subject == Subject::Tourism {
        return Vec::new();
    }
    let metric = recipe.metric();
    let figure = |row: &Row| row.values.get(metric).and_then(Value::as_f64);
    let before: HashMap<Vec<&str>, Option<f64>> = rows
        .iter()
        .filter(|row| row.year == year - 1)
        .filter_map(|row| Some((group(recipe, row)?, figure(row))))
        .collect();
    let compare = |row: &Row| {
        let previous = group(recipe, row).and_then(|group| before.get(&group).copied()).flatten();
        let current = figure(row);
        // The way short crops are measured changed in 2022, and the source does not say which
        // cycles keep their old meaning.
        let broken = recipe.subject == Subject::Crops && year == 2022;
        let change = previous
            .zip(current)
            .filter(|(old, _)| *old > 0.0 && !broken)
            .map(|(old, new)| (new - old) / old * 100.0);
        Comparison {
            metric: metric.into(),
            previous_year: year - 1,
            year,
            previous,
            current,
            change_percent: change,
            comparison_status: match change {
                _ if broken => Standing::MethodologyBreak,
                Some(_) => Standing::Comparable,
                None => Standing::NoBaseline,
            },
            group: recipe
                .dimensions()
                .map(|name| (name.to_owned(), row.values.get(name).cloned().unwrap_or_default()))
                .collect(),
        }
    };
    rows.iter().filter(|row| row.year == year).map(compare).collect()
}

/// What tells a group from the others. `None` when the source left a label empty, because two
/// empty labels may be two different things.
fn group<'r>(recipe: &Recipe, row: &'r Row) -> Option<Vec<&'r str>> {
    recipe.dimensions().map(|name| row.label(name)).collect()
}
