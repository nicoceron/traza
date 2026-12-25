//! Colombian tax identifiers. A valid check digit says the number is well formed. It never
//! says that the company exists or that its RUT was verified.

use serde::Serialize;

const WEIGHTS: [u32; 15] = [3, 7, 13, 17, 19, 23, 29, 37, 41, 43, 47, 53, 59, 67, 71];

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum CheckDigit {
    /// The source gave no check digit.
    Absent,
    Valid,
    Invalid,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Nit {
    pub base: String,
    pub check_digit: CheckDigit,
}

/// DIAN modulo 11 check digit.
pub fn check_digit(base: &str) -> Option<u32> {
    if base.is_empty() || base.len() > WEIGHTS.len() || !base.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let sum: u32 = base.bytes().rev().zip(WEIGHTS).map(|(b, w)| u32::from(b - b'0') * w).sum();
    let rest = sum % 11;
    Some(if rest > 1 { 11 - rest } else { rest })
}

/// Reads `900123456`, `900.123.456-7`, `NIT 900123456 - 7` or `9001234567`.
///
/// A trailing digit without a hyphen is treated as a check digit only when the number has ten
/// digits, starts as a company NIT and the digit is correct.
pub fn parse(value: &str) -> Option<Nit> {
    let text = value.trim();
    let text = text
        .strip_prefix(|c: char| c.is_ascii_alphabetic())
        .map_or(text, |_| text.trim_start_matches(|c: char| !c.is_ascii_digit()));
    let (body, suffix) = match text.rsplit_once(['-', '–']) {
        Some((body, suffix)) if suffix.trim().len() == 1 => (body, suffix.trim().chars().next()),
        _ => (text, None),
    };
    let digits: String = body.chars().filter(char::is_ascii_digit).collect();
    let noise =
        body.chars().any(|c| !c.is_ascii_digit() && !matches!(c, '.' | ',' | ' ' | '\u{a0}'));
    let base = digits.trim_start_matches('0');
    if noise || !(5..=15).contains(&base.len()) {
        return None;
    }
    if let Some(suffix) = suffix {
        let given = suffix.to_digit(10)?;
        let state =
            if check_digit(base) == Some(given) { CheckDigit::Valid } else { CheckDigit::Invalid };
        return Some(Nit { base: base.into(), check_digit: state });
    }
    if base.len() == 10 && base.starts_with(['8', '9']) {
        let (body, last) = base.split_at(9);
        if check_digit(body) == last.parse().ok() {
            return Some(Nit { base: body.into(), check_digit: CheckDigit::Valid });
        }
    }
    Some(Nit { base: base.into(), check_digit: CheckDigit::Absent })
}

/// The number of a company, when that is what the text holds. The tax office gives companies nine
/// digits that start with eight or nine. The numbers of people that start alike are shorter.
pub fn company(value: &str) -> Option<String> {
    let base = parse(value)?.base;
    (base.len() == 9 && base.starts_with(['8', '9'])).then_some(base)
}

/// `900123456` becomes `900.123.456-8`.
pub fn display(base: &str) -> String {
    let grouped = crate::fmt::group(base);
    check_digit(base).map_or(grouped.clone(), |digit| format!("{grouped}-{digit}"))
}
