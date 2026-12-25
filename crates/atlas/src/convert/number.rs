//! Amounts written with the marks of Spanish, of English or of a spreadsheet.

use rust_decimal::Decimal;

use crate::source::Kind;

/// Whether the comma of `12,5` can only mark decimals.
pub fn comma_decimals(value: &str) -> bool {
    let digits = |text: &str| !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit());
    value.trim().split_once(',').is_some_and(|(before, after)| {
        let before = before.trim_start_matches(['-', '$', ' ']);
        digits(&before.replace('.', "")) && digits(after) && after.len() != 3
    })
}

/// The number a text says, or nothing when it says something else.
///
/// `whole` when the column counts things or pesos, where `1.234` can only be a thousand and
/// some. `comma` when other values of the column use it for decimals.
pub fn read(written: &str, whole: bool, kind: Kind, comma: bool) -> Option<Decimal> {
    // The portal writes its own numbers in one single way.
    if kind == Kind::Number {
        return written.parse().ok().or_else(|| Decimal::from_scientific(written).ok());
    }
    let mut text = written.to_lowercase();
    for noise in ["cop", "col$", "$", "%", "'", "’", " ", "\u{a0}"] {
        text = text.replace(noise, "");
    }
    let negative = text.starts_with('-') || text.starts_with('(') && text.ends_with(')');
    let text = text.trim_matches(['(', ')', '-', '+']);
    if let Some((_, power)) = text.split_once("e+")
        && power.bytes().all(|b| b.is_ascii_digit())
    {
        return Decimal::from_scientific(text).ok();
    }
    if text.is_empty() || !text.bytes().all(|b| b.is_ascii_digit() || matches!(b, b'.' | b',')) {
        return None;
    }
    let plain = marks(text, whole, comma)?;
    let number: Decimal = plain.parse().ok()?;
    Some(if negative { -number } else { number })
}

/// Leaves one point for the decimals and nothing between thousands.
fn marks(text: &str, whole: bool, comma: bool) -> Option<String> {
    let (dots, commas) = (text.matches('.').count(), text.matches(',').count());
    let drop = |mark: char| groups(text, mark).then(|| text.replace(mark, ""));
    match (dots, commas) {
        (0, 0) => Some(text.to_owned()),
        // The last mark is the one of the decimals.
        (_, 1) if dots > 0 && text.rfind(',') > text.rfind('.') => {
            let (before, after) = text.split_once(',')?;
            groups(before, '.').then(|| format!("{}.{after}", before.replace('.', "")))
        }
        (1, _) if commas > 0 => {
            let (before, after) = text.split_once('.')?;
            groups(before, ',').then(|| format!("{}.{after}", before.replace(',', "")))
        }
        (0, 1) if whole && !comma && groups(text, ',') => drop(','),
        (0, 1) => Some(text.replace(',', ".")),
        (1, 0) if (whole || comma) && groups(text, '.') => drop('.'),
        (1, 0) => Some(text.to_owned()),
        (0, _) => drop(','),
        (_, 0) => drop('.'),
        _ => None,
    }
}

/// Whether the mark separates groups of three digits: `1.234.567`.
fn groups(text: &str, mark: char) -> bool {
    let mut parts = text.split(mark);
    let first = parts.next().unwrap_or_default();
    (1..=3).contains(&first.len()) && first != "0" && parts.all(|part| part.len() == 3)
}
