//! Colombian number formatting: `.` groups thousands and `,` separates decimals.

use rust_decimal::{Decimal, prelude::ToPrimitive};

/// Groups a run of digits: `1234567` becomes `1.234.567`.
pub fn group(digits: &str) -> String {
    let mut out = String::with_capacity(digits.len() + digits.len() / 3);
    for (index, c) in digits.chars().enumerate() {
        if index > 0 && (digits.len() - index).is_multiple_of(3) {
            out.push('.');
        }
        out.push(c);
    }
    out
}

pub fn int(value: impl Into<i128>) -> String {
    let value = value.into();
    let sign = if value < 0 { "-" } else { "" };
    format!("{sign}{}", group(&value.unsigned_abs().to_string()))
}

/// Decimal with up to `places` digits after the comma.
pub fn dec(value: Decimal, places: u32) -> String {
    let rounded = value.round_dp(places).normalize();
    let text = rounded.abs().to_string();
    let (whole, fraction) = text.split_once('.').unwrap_or((&text, ""));
    let sign = if rounded.is_sign_negative() && !rounded.is_zero() { "-" } else { "" };
    if fraction.is_empty() {
        format!("{sign}{}", group(whole))
    } else {
        format!("{sign}{},{fraction}", group(whole))
    }
}

pub fn float(value: f64, places: u32) -> String {
    Decimal::from_f64_retain(value).map_or_else(|| "Sin dato".into(), |value| dec(value, places))
}

/// Full amount in pesos: `$ 1.250.000`.
pub fn cop(value: Decimal) -> String {
    format!("$ {}", dec(value, 0))
}

/// Short amount in pesos. In Spanish a billion is a million millions, so the scale is always
/// written in millions to avoid that confusion.
pub fn cop_short(value: Decimal) -> String {
    let amount = value.abs().to_f64().unwrap_or_default();
    let millions = value / Decimal::from(1_000_000);
    if amount < 1_000_000.0 {
        cop(value)
    } else if amount < 100_000_000.0 {
        format!("$ {} millones", dec(millions, 1))
    } else {
        format!("$ {} millones", dec(millions, 0))
    }
}

/// Bytes in the unit a person would use.
pub fn bytes(value: u64) -> String {
    const UNITS: [&str; 5] = ["B", "KB", "MB", "GB", "TB"];
    let mut amount = value as f64;
    let mut unit = 0;
    while amount >= 1000.0 && unit < UNITS.len() - 1 {
        amount /= 1000.0;
        unit += 1;
    }
    let places = u32::from(unit > 0 && amount < 100.0);
    format!("{} {}", float(amount, places), UNITS[unit])
}

/// `1 caso`, `3 casos`.
pub fn count(value: impl Into<i128>, one: &str, many: &str) -> String {
    let value = value.into();
    format!("{} {}", int(value), if value == 1 { one } else { many })
}
