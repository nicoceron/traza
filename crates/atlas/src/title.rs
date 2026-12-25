//! Writes shouted names as people write them. A quarter of the tables are published in capitals
//! and without accents: `REGISTRO DE ACTIVOS DE INFORMACION` is hard to read in a list.

use std::{collections::HashMap, sync::LazyLock};

use traza_kit::text::fold;

/// How the words of shouted names are written inside the descriptions of the same catalogue.
/// `examples/lint.rs written` makes the list.
static WRITTEN: LazyLock<HashMap<&'static str, &'static str>> = LazyLock::new(|| {
    include_str!("../model/written.txt")
        .lines()
        .filter(|line| !line.starts_with('#'))
        .filter_map(|line| line.split_once('\t'))
        .collect()
});

/// The name with single spaces and, when it is shouted, in sentence case.
pub fn tidy(name: &str) -> String {
    let spaced = name.replace('_', " ");
    let mut text = spaced.split_whitespace().collect::<Vec<_>>().join(" ");
    if shouted(&text) {
        text = lowered(&text);
    }
    let text = text.trim_matches(['"', '“', '”', '.', ' ', ',', ';']);
    let mut letters = text.chars();
    let first = letters.next().map(|c| c.to_uppercase().to_string()).unwrap_or_default();
    first + letters.as_str()
}

/// A value as people write it. `HUILA` is Huila, and `NIT` or `A-201` stay as they are.
pub fn quiet(value: &str) -> String {
    let word = |c: char| c.is_alphabetic() && !c.is_lowercase() || c == ' ';
    if value.chars().count() >= 4 && value.chars().all(word) {
        accented(value)
    } else {
        tidy(value)
    }
}

/// Whether it has more than one long word and few small letters.
pub fn shouted(text: &str) -> bool {
    let small = text.chars().filter(|c| c.is_lowercase()).count();
    let large = text.chars().filter(|c| c.is_uppercase()).count();
    large >= 8 && small * 3 < large
}

/// Folded words with the accents and capitals that people give them: `residencia dane` is
/// `Residencia DANE`.
pub fn accented(words: &str) -> String {
    let text = lowered(words);
    let mut letters = text.chars();
    letters.next().map(|first| first.to_uppercase().collect::<String>()).unwrap_or_default()
        + letters.as_str()
}

fn lowered(text: &str) -> String {
    let mut written = String::with_capacity(text.len());
    let mut word = String::new();
    for c in text.chars().chain([' ']) {
        if c.is_alphanumeric() {
            word.push(c);
            continue;
        }
        if !word.is_empty() {
            let folded = fold(&word);
            match WRITTEN.get(folded.as_str()) {
                Some(known) => written.push_str(known),
                None => written.push_str(&word.to_lowercase()),
            }
            word.clear();
        }
        written.push(c);
    }
    written.trim_end().to_owned()
}
