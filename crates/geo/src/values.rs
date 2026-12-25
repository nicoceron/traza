//! Reads one published value under the reviewed rules of its column.
//!
//! Nothing is corrected or guessed. What the source leaves empty is missing. What breaks a rule is
//! treated as not published and counted apart, so that people can see how often it happened.

use chrono::{DateTime, Datelike, NaiveDate, Utc};
use serde_json::Value;
use traza_kit::fmt;

use crate::layers::{Derived, Field, Stored};

/// Longest text kept from a source.
const LONGEST: usize = 120;

#[derive(Debug, Clone, PartialEq)]
pub enum Outcome {
    Known(Value),
    /// The source left it empty.
    Missing,
    /// The source wrote something outside the reviewed rules.
    Refused,
}

pub fn read(field: &Field, raw: &Value) -> Outcome {
    let blank = match raw {
        Value::Null => true,
        Value::String(text) => text.trim().is_empty(),
        _ => false,
    };
    if blank {
        return Outcome::Missing;
    }
    let value = match field.derived {
        Some(Derived::Hour) => hour(raw).and_then(|hour| whole(field, hour as f64)),
        Some(Derived::Weekday) => {
            day(raw).and_then(|day| whole(field, f64::from(day.weekday().number_from_monday())))
        }
        Some(Derived::Month) => day(raw).map(|day| day.format("%Y-%m").to_string().into()),
        None => match field.stored {
            Stored::Text => text(field, raw),
            Stored::Date => day(raw)
                .filter(|day| (1990..=Utc::now().year() + 1).contains(&day.year()))
                .map(|day| day.to_string().into()),
            _ => number(raw).and_then(|value| {
                if field.stored.is_whole() { whole(field, value) } else { measure(field, value) }
            }),
        },
    };
    value.map_or(Outcome::Refused, Outcome::Known)
}

fn text(field: &Field, raw: &Value) -> Option<Value> {
    let text = match raw {
        Value::String(text) => text.trim().to_owned(),
        Value::Number(number) => number.to_string(),
        _ => return None,
    };
    let listed =
        field.categories.is_empty() || field.categories.iter().any(|(key, _)| *key == text);
    listed.then(|| text.chars().take(LONGEST).collect::<String>().into())
}

fn number(raw: &Value) -> Option<f64> {
    let value = match raw {
        Value::Number(number) => number.as_f64()?,
        // Some publishers send decimals as text with a comma.
        Value::String(text) => text.trim().replace(',', ".").parse().ok()?,
        _ => return None,
    };
    value.is_finite().then_some(value)
}

fn measure(field: &Field, value: f64) -> Option<Value> {
    let within = field.range.is_none_or(|(low, high)| (low as f64..=high as f64).contains(&value));
    within.then(|| value.into())
}

fn whole(field: &Field, value: f64) -> Option<Value> {
    if value.fract() != 0.0 || measure(field, value).is_none() {
        return None;
    }
    let value = value as i64;
    let key = value.to_string();
    let listed = field.categories.is_empty() || field.categories.iter().any(|(k, _)| *k == key);
    listed.then(|| value.into())
}

/// Hour of a text such as `14:30:00`.
fn hour(raw: &Value) -> Option<i64> {
    let (hour, _) = raw.as_str()?.trim().split_once(':')?;
    let clock = (1..=2).contains(&hour.len()) && hour.bytes().all(|b| b.is_ascii_digit());
    if clock { hour.parse().ok() } else { None }
}

/// The map services send a date as the milliseconds of its midnight in UTC.
fn day(raw: &Value) -> Option<NaiveDate> {
    let Value::Number(number) = raw else { return None };
    DateTime::from_timestamp_millis(number.as_f64()? as i64).map(|moment| moment.date_naive())
}

/// A stored number as people read it, with the unit of its column.
pub fn shown(field: &Field, value: f64) -> String {
    let places = if field.stored.is_whole() { 0 } else { 1 };
    match field.unit {
        Some("COP/m²") => format!("$ {} por m²", fmt::float(value, 0)),
        Some(unit) => format!("{} {unit}", fmt::float(value, places)),
        None => fmt::float(value, places),
    }
}
