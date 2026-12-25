//! What the name of a map says: the place it covers, its scale and its year.

use traza_kit::text::fold;
use traza_territory::places::{self, Level, Place};

/// The places whose codes appear in a glued name: `carto1000jerico05368000`.
pub(super) fn codes(name: &str) -> Vec<&'static Place> {
    let mut found: Vec<&'static Place> = Vec::new();
    let mut at = 0;
    while let Some(start) = name[at..].find(|c: char| c.is_ascii_digit()).map(|start| at + start) {
        let size = name[start..].find(|c: char| !c.is_ascii_digit());
        let end = size.map_or(name.len(), |size| start + size);
        let word = name[at..start].trim_matches(|c: char| !c.is_alphabetic());
        at = end;
        let Some(place) = coded(&name[start..end], word) else { continue };
        if !found.iter().any(|other| other.code == place.code) {
            found.push(place);
        }
    }
    found
}

/// The place with this code, or the one with this name when the code was mistyped.
fn coded(digits: &str, name: &str) -> Option<&'static Place> {
    if digits.len() < 5 {
        return None;
    }
    // A name that ends in a number leaves one digit more at the front: `caponera1` `19300006`.
    let last = digits.len().checked_sub(8).map(|from| &digits[from..]);
    let exact = [last, digits.get(..8), Some(digits).filter(|digits| digits.len() == 5)];
    if let Some(place) = exact.into_iter().flatten().find_map(places::get) {
        return Some(place);
    }
    let glued = |place: &Place| fold(&place.name).replace([' ', '.', ','], "");
    let mut same = places::divisions()
        .filter(|place| place.level == Level::Municipality && glued(place) == name);
    let named = same.next().filter(|_| same.next().is_none());
    // Centers numbered after the list was published still belong to their municipality.
    named.or_else(|| places::get(&digits[..5]))
}

pub(super) fn municipality(place: &'static Place) -> Option<&'static Place> {
    if place.level == Level::Center { place.parent() } else { Some(place) }
}

/// Departments and municipalities that a title or its keywords name.
pub(super) fn place(title: &str, keywords: &[String]) -> Option<&'static Place> {
    let after = |level: Level, marks: &[&str], within: Option<&str>| {
        let lower = fold(title);
        marks.iter().find_map(|mark| {
            let mut from = 0;
            while let Some(at) = lower[from..].find(mark) {
                let rest = &lower[from + at + mark.len()..];
                if let Some(place) = longest(level, rest, within) {
                    return Some(place);
                }
                from += at + mark.len();
            }
            None
        })
    };
    // Several places among the keywords mean that it is about all of them.
    let words = |level: Level, marks: &[&str], within: Option<&str>| {
        let mut found = keywords.iter().filter_map(|word| {
            let word = fold(word);
            let name = marks.iter().find_map(|mark| word.strip_prefix(mark)).unwrap_or(&word);
            // The country is also the name of a municipality in Huila.
            (name != "colombia").then(|| places::named(level, name, within)).flatten()
        });
        let first = found.next()?;
        found.all(|other| other.code == first.code).then_some(first)
    };
    const DEPARTMENT: &[&str] = &["departamento de ", "departamento del ", "depto. "];
    const MUNICIPALITY: &[&str] = &["municipio de ", "municipio del "];
    let department = after(Level::Department, DEPARTMENT, None)
        .or_else(|| words(Level::Department, DEPARTMENT, None));
    let within = department.map(|place| place.code);
    after(Level::Municipality, MUNICIPALITY, within)
        .or_else(|| words(Level::Municipality, MUNICIPALITY, within))
        .or(department)
}

/// The longest run of words from here that is the name of a place.
fn longest(level: Level, text: &str, within: Option<&str>) -> Option<&'static Place> {
    let end = text.find(['.', ',', ';', ':', '(', '-']).unwrap_or(text.len());
    let words: Vec<&str> = text[..end].split_whitespace().take(7).collect();
    (1..=words.len()).rev().find_map(|size| places::named(level, &words[..size].join(" "), within))
}

pub(super) fn scale(name: &str) -> Option<u32> {
    let rest = name.split_once("1:")?.1.trim_start();
    let digits: String = rest
        .chars()
        .take_while(|c| c.is_ascii_digit() || matches!(c, '.' | ' '))
        .filter(char::is_ascii_digit)
        .collect();
    digits.parse().ok().filter(|scale| (100..=10_000_000).contains(scale))
}

/// The year a name declares, or the last one it mentions.
pub(super) fn year(name: &str) -> Option<i32> {
    let valid = |year: &i32| (1930..=2035).contains(year);
    let mut last = None;
    let mut digits = String::new();
    for c in name.chars().chain([' ']) {
        if c.is_ascii_digit() {
            digits.push(c);
            continue;
        }
        if digits.len() == 4 {
            last = digits.parse().ok().filter(valid).or(last);
        }
        digits.clear();
    }
    last
}

pub(super) fn first_year(date: &str) -> Option<i32> {
    date.get(..4)?.parse().ok()
}
