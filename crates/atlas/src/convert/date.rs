//! Days, months, years and periods in the ways offices write them.

use chrono::{Datelike, Days, NaiveDate};
use rust_decimal::Decimal;

const MONTHS: [&str; 12] = [
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
];

/// Whether `12/31/2024` shows that the month goes first.
pub fn month_first(value: &str) -> bool {
    let day = value.split_whitespace().next().unwrap_or_default();
    let parts: Vec<u32> = day.split(['/', '-']).filter_map(|part| part.parse().ok()).collect();
    matches!(parts.as_slice(), [first, second, year]
        if *first <= 12 && (13..=31).contains(second) && *year > 31)
}

/// A day between 1900 and 2100.
pub fn read(written: &str, month_first: bool) -> Option<NaiveDate> {
    let text = written.trim();
    let day = text.split(['T', ' ']).next().unwrap_or_default();
    let parts: Vec<&str> = day.split(['/', '-', '.']).collect();
    let found = match parts.as_slice() {
        [a, b, c] if a.len() == 4 => day_of(a.parse().ok()?, month_of(b)?, c.parse().ok()?),
        [a, b, c] => {
            let year: i32 = c.parse().ok()?;
            let year = if c.len() == 2 { year + if year < 50 { 2000 } else { 1900 } } else { year };
            let (first, second) = (a.parse::<u32>().ok()?, month_of(b));
            match second {
                // "31-ene-2024"
                Some(month) if b.parse::<u32>().is_err() => day_of(year, month, first),
                _ => {
                    let second = b.parse::<u32>().ok()?;
                    let swap = month_first && first <= 12 || second > 12;
                    let (day, month) = if swap { (second, first) } else { (first, second) };
                    day_of(year, month, day)
                }
            }
        }
        [one] if one.len() == 8 && one.bytes().all(|b| b.is_ascii_digit()) => {
            day_of(one[..4].parse().ok()?, one[4..6].parse().ok()?, one[6..].parse().ok()?)
        }
        // Spreadsheets count the days since the end of 1899.
        [one] if one.len() == 5 => {
            let days: u64 = one.parse().ok()?;
            NaiveDate::from_ymd_opt(1899, 12, 30)?.checked_add_days(Days::new(days))
        }
        _ => spelled(text),
    };
    found.filter(|date| (1900..=2100).contains(&date.year()))
}

fn day_of(year: i32, month: u32, day: u32) -> Option<NaiveDate> {
    NaiveDate::from_ymd_opt(year, month, day)
}

/// `31 de enero de 2024`, `enero 31 de 2024`, `martes, 31 de enero de 2024`.
fn spelled(text: &str) -> Option<NaiveDate> {
    let words = traza_kit::text::words(text);
    let month = words.iter().find_map(|word| named(word))?;
    let numbers: Vec<i32> = words.iter().filter_map(|word| word.parse().ok()).collect();
    let year = *numbers.iter().find(|number| **number >= 1900)?;
    let day = *numbers.iter().find(|number| (1..=31).contains(*number))?;
    day_of(year, month, u32::try_from(day).ok()?)
}

/// The month of `ene`, `Enero`, `sept.` or `1`.
fn month_of(text: &str) -> Option<u32> {
    match text.parse::<u32>() {
        Ok(number) => (1..=12).contains(&number).then_some(number),
        Err(_) => named(&traza_kit::text::fold(text)),
    }
}

fn named(word: &str) -> Option<u32> {
    let word = word.trim_end_matches('.');
    let word = if word == "setiembre" || word == "set" { "septiembre" } else { word };
    let at = MONTHS.iter().position(|month| word.len() >= 3 && month.starts_with(word))?;
    u32::try_from(at + 1).ok()
}

/// `2024`, `2,024`, `2024.0` or the year of a whole date.
pub fn year(written: &str) -> Option<Decimal> {
    let plain = written.trim_end_matches(".0").replace([',', '.', ' '], "");
    let year = match plain.parse::<i32>() {
        Ok(year) if plain.len() == 4 => year,
        _ => read(written, false)?.year(),
    };
    (1900..=2100).contains(&year).then(|| Decimal::from(year))
}

/// The month from one to twelve.
pub fn month(folded: &str) -> Option<Decimal> {
    let plain = folded.trim_end_matches(".0");
    let words = traza_kit::text::words(plain);
    let named = words.iter().find_map(|word| named(word));
    let month =
        named.or_else(|| month_of(plain)).or_else(|| read(folded, false).map(|d| d.month()));
    month.map(Decimal::from)
}

/// A year, or a year and its part: `2024`, `2024-03`, `2024-S1`, `2024-T2`.
pub fn period(folded: &str) -> Option<String> {
    let words = traza_kit::text::words(folded.trim_end_matches(".0"));
    let is_year = |text: &str| {
        text.len() == 4 && text.parse().is_ok_and(|year: i32| (1900..=2100).contains(&year))
    };
    let part = |word: &str| match word {
        "1" | "01" | "i" | "primer" | "primero" => Some(1),
        "2" | "02" | "ii" | "segundo" => Some(2),
        "3" | "03" | "iii" | "tercer" | "tercero" => Some(3),
        "4" | "04" | "iv" | "cuarto" => Some(4),
        _ => None,
    };
    let letter = |start: &str| words.iter().any(|word| word.starts_with(start));
    match words.as_slice() {
        [one] if is_year(one) => Some(one.clone()),
        // 202403 and 2024s1
        [one] if one.len() == 6 && one.is_ascii() && is_year(&one[..4]) => {
            let rest = &one[4..];
            match rest.as_bytes() {
                [b's' | b't', b'1'..=b'4'] => {
                    Some(format!("{}-{}", &one[..4], rest.to_uppercase()))
                }
                _ => month_of(rest).map(|month| format!("{}-{month:02}", &one[..4])),
            }
        }
        // 20241 is the first half of an academic year
        [one] if one.len() == 5 && is_year(&one[..4]) => {
            matches!(&one[4..], "1" | "2").then(|| format!("{}-S{}", &one[..4], &one[4..]))
        }
        _ => {
            let year = words.iter().find(|word| is_year(word))?;
            if let Some(month) = words.iter().find_map(|word| named(word)) {
                return Some(format!("{year}-{month:02}"));
            }
            let part = words.iter().filter(|word| *word != year).find_map(|word| part(word));
            match part {
                Some(part) if letter("trim") => Some(format!("{year}-T{part}")),
                Some(part) if letter("sem") || part <= 2 => Some(format!("{year}-S{part}")),
                _ => read(folded, false).map(|date| date.format("%Y-%m").to_string()),
            }
        }
    }
}

/// An hour of the day as `13:45`.
pub fn hour(folded: &str) -> Option<String> {
    let clock = folded.split(['t', ' ']).find(|part| part.contains(':')).unwrap_or(folded);
    let numbers: Vec<u32> =
        clock.split(|c: char| !c.is_ascii_digit()).filter_map(|part| part.parse().ok()).collect();
    let (mut hour, minute) = match numbers.as_slice() {
        [hour, minute, ..] => (*hour, *minute),
        [one] if clock.len() == 4 => (one / 100, one % 100),
        [one] if *one < 24 => (*one, 0),
        _ => return None,
    };
    let mark: String = folded.chars().filter(char::is_ascii_alphabetic).collect();
    if mark.ends_with("pm") && hour < 12 {
        hour += 12;
    } else if mark.ends_with("am") && hour == 12 {
        hour = 0;
    }
    (hour < 24 && minute < 60).then(|| format!("{hour:02}:{minute:02}"))
}
