//! Coordinates. The country lies between Leticia and San Andrés, so anything outside is odd.

use serde_json::Value as Json;

use super::Value;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Axis {
    Latitude,
    Longitude,
}

impl Axis {
    fn holds(self, degrees: f64) -> bool {
        match self {
            Self::Latitude => (-4.3..=16.2).contains(&degrees),
            Self::Longitude => (-84.8..=-66.8).contains(&degrees),
        }
    }
}

/// `4.60971`, `4,60971`, `4°36'35"N` or a longitude without its sign.
pub fn degrees(written: &str, axis: Axis) -> Value {
    read(written, axis).map_or_else(
        || Value::Odd(written.to_owned()),
        |degrees| {
            let exact = rust_decimal::Decimal::from_f64_retain(degrees);
            exact.map_or(Value::Nothing, |exact| Value::Number(exact.round_dp(6)))
        },
    )
}

fn read(written: &str, axis: Axis) -> Option<f64> {
    let text = written.trim().replace(',', ".");
    let number = text.parse::<f64>().ok().or_else(|| sexagesimal(&text))?;
    if number == 0.0 {
        return None;
    }
    // Everything here is west of Greenwich, and some offices leave the sign out.
    let number = if axis == Axis::Longitude { -number.abs() } else { number };
    axis.holds(number).then_some(number)
}

/// Degrees, minutes and seconds.
fn sexagesimal(text: &str) -> Option<f64> {
    if !text.contains(['°', 'º', '\'']) {
        return None;
    }
    let parts: Vec<f64> = text
        .split(|c: char| !c.is_ascii_digit() && c != '.')
        .filter_map(|part| part.parse().ok())
        .collect();
    let [degrees, rest @ ..] = parts.as_slice() else { return None };
    let minutes = rest.first().copied().unwrap_or(0.0);
    let seconds = rest.get(1).copied().unwrap_or(0.0);
    if minutes >= 60.0 || seconds >= 60.0 {
        return None;
    }
    let value = degrees + minutes / 60.0 + seconds / 3600.0;
    let south = text.starts_with('-') || text.to_uppercase().contains('S');
    Some(if south { -value } else { value })
}

/// A point as the portal sends it, or both coordinates in one text.
pub fn point(raw: &Json) -> Value {
    let (lat, lon) = match raw {
        Json::Object(shape) => {
            let axis = |at: usize| shape.get("coordinates")?.get(at)?.as_f64();
            let named = |name: &str| shape.get(name)?.as_str()?.parse::<f64>().ok();
            let lat = axis(1).or_else(|| named("latitude"));
            let lon = axis(0).or_else(|| named("longitude"));
            match (lat, lon) {
                (Some(lat), Some(lon)) => (lat, lon),
                _ => return Value::Nothing,
            }
        }
        Json::String(text) => {
            let numbers: Vec<f64> = text
                .split(|c: char| !(c.is_ascii_digit() || matches!(c, '.' | '-')))
                .filter_map(|part| part.parse().ok())
                .collect();
            match numbers.as_slice() {
                // "POINT (-74.08 4.60)" gives the longitude first.
                [lon, lat] if text.to_uppercase().contains("POINT") => (*lat, *lon),
                [lat, lon] => (*lat, *lon),
                [] => return Value::Nothing,
                _ => return Value::Odd(text.clone()),
            }
        }
        _ => return Value::Nothing,
    };
    if Axis::Latitude.holds(lat) && Axis::Longitude.holds(lon) {
        Value::Point { lat, lon }
    } else {
        Value::Odd(format!("{lat}, {lon}"))
    }
}
