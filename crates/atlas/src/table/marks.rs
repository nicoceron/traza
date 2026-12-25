//! What the columns of a table say of each other: the letters of each sex, the counts that go
//! together and the words that tell two of them apart.

use std::collections::HashMap;

use super::Mapped;
use crate::{
    column::{Meaning, Sure, Why},
    model::{Model, Role},
    source::{Column, Kind},
};

/// Several numbers that count the same thing by district, age or sex explain each other.
pub(super) fn confirm_wide(meanings: &mut [Meaning], cols: &[Column]) {
    let key = |meaning: &Meaning, col: &Column| {
        let says = meaning.says.filter(|says| says.role == Role::Measure)?;
        (col.kind == Kind::Number && meaning.why != Why::Description)
            .then(|| (meaning.thing.map(|thing| thing.id), says.id))
    };
    let mut times: HashMap<_, usize> = HashMap::new();
    for (meaning, col) in meanings.iter().zip(cols) {
        if let Some(key) = key(meaning, col) {
            *times.entry(key).or_default() += 1;
        }
    }
    for (meaning, col) in meanings.iter_mut().zip(cols) {
        if meaning.sure == Sure::Likely && key(meaning, col).is_some_and(|key| times[&key] >= 4) {
            meaning.sure = Sure::Rule;
        }
    }
}

/// What a final "M" counts: men beside an "F", women beside an "H".
pub(super) fn letter_m(cols: &[Column]) -> Option<&'static str> {
    let ends = |letter: &str| {
        let with = |kind| {
            cols.iter()
                .filter(|col| col.kind == kind)
                .filter(|col| last_letter(col).is_some_and(|(_, last)| last == letter))
                .count()
        };
        // Counts written as text are only trusted when there are several.
        with(Kind::Number) > 0 || with(Kind::Text) >= 3
    };
    match (ends("m"), ends("f"), ends("h")) {
        (true, true, _) => Some("hombres"),
        (true, false, true) => Some("mujeres"),
        _ => None,
    }
}

/// The rest of the name and its last letter, when it stands alone and the column counts.
fn last_letter(col: &Column) -> Option<(&str, String)> {
    let name = col.name.trim();
    let name = name.strip_suffix(')').unwrap_or(name);
    let (at, last) = name.char_indices().next_back()?;
    let rest = &name[..at];
    let alone = rest.is_empty() || rest.ends_with([' ', '_', '-', '.', '(']);
    let counts = matches!(col.kind, Kind::Number | Kind::Text);
    (counts && alone).then(|| (rest, last.to_lowercase().to_string()))
}

pub(super) fn spell_sex(col: &Column, m: Option<&'static str>) -> Option<String> {
    let m = m?;
    let (rest, last) = last_letter(col)?;
    let word = match last.as_str() {
        "f" => "mujeres",
        "h" => "hombres",
        "m" => m,
        _ => return None,
    };
    Some(format!("{rest} {word}"))
}

/// Columns of one table that would read the same keep the words of their names that differ:
/// `Machos de 12 meses` and `Hembras de 12 meses` are not one count.
pub(super) fn tell_apart(model: &Model, cols: &[Column], columns: &mut [Mapped]) {
    let mut groups: HashMap<String, Vec<usize>> = HashMap::new();
    for (at, column) in columns.iter().enumerate() {
        // A code that finds its thing in other tables is left as it is.
        let joins = column.role() == Some(Role::Key) && column.hub().is_some();
        if column.says.is_some() && !joins {
            groups.entry(column.target.clone()).or_default().push(at);
        }
    }
    for (target, group) in groups.into_iter().filter(|(_, group)| group.len() > 1) {
        let mut known: Vec<&str> = target.split(['.', '@', '_', ' ']).collect();
        known.push(if known.contains(&"anio") { "ano" } else { "" });
        let own = |names: Vec<Vec<String>>| -> Vec<String> {
            let differs = |word: &&String| {
                !known.contains(&word.as_str()) && !names.iter().all(|name| name.contains(word))
            };
            let first = |name: &Vec<String>| {
                name.iter().filter(differs).take(8).cloned().collect::<Vec<_>>().join(" ")
            };
            names.iter().map(first).collect()
        };
        let clash = |found: &[String]| (1..found.len()).any(|at| found[..at].contains(&found[at]));
        let read = |at: &usize| {
            let words = model.vocabulary.read(&cols[*at].name);
            words.into_iter().map(|word| word.text).collect()
        };
        // "No" and "Si" say nothing in a sentence and everything here.
        let answers = group.iter().any(|at| {
            let name = traza_kit::text::words(&cols[*at].name);
            let counts = columns[*at].role() == Some(Role::Measure);
            name.iter().any(|word| word == "si" || word == "no" && counts)
        });
        let mut found = own(group.iter().map(read).collect());
        if answers || clash(&found) {
            let written = |at: &usize| {
                let mut words = traza_kit::text::words(&cols[*at].name);
                words.retain(|word| !matches!(word.as_str(), "de" | "del" | "la" | "el" | "en"));
                words
            };
            found = own(group.iter().map(written).collect());
        }
        for place in 0..group.len() {
            if found[..place].contains(&found[place]) {
                found[place] = format!("{} {}", found[place], place + 1).trim().to_owned();
            }
            if !found[place].is_empty() {
                let column = &mut columns[group[place]];
                let mark = if column.detail.is_empty() { '@' } else { ' ' };
                column.target = format!("{target}{mark}{}", found[place]);
                column.detail = format!("{} {}", column.detail, found[place]).trim().to_owned();
            }
        }
    }
}
