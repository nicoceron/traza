//! Nothing is said that the results do not say. Every quoted text, number, date and relation of
//! a sentence has to be in the results it cites, whoever wrote the sentence.

use std::{collections::HashSet, sync::LazyLock};

use regex::Regex;
use rust_decimal::{Decimal, RoundingStrategy::MidpointAwayFromZero};

use crate::observe::{Draft, FactKind};

pub static QUOTED: LazyLock<Regex> = LazyLock::new(|| rule("«([^«»]{1,500})»"));
pub static DATE: LazyLock<Regex> = LazyLock::new(|| rule(r"\b[0-9]{4}-[0-9]{2}-[0-9]{2}\b"));
static NUMBER: LazyLock<Regex> = LazyLock::new(|| rule(r"-?[0-9][0-9.,]*"));

pub fn rule(pattern: &str) -> Regex {
    Regex::new(pattern).expect("a reviewed pattern")
}

/// A stretch of a sentence.
pub enum Piece<'a> {
    Own(&'a str),
    /// Words of a result, without their quotes.
    Quoted(&'a str),
}

pub fn pieces(text: &str) -> Vec<Piece<'_>> {
    let mut pieces = Vec::new();
    let mut end = 0;
    for found in QUOTED.captures_iter(text) {
        let (Some(whole), Some(inside)) = (found.get(0), found.get(1)) else { continue };
        pieces.push(Piece::Own(&text[end..whole.start()]));
        pieces.push(Piece::Quoted(inside.as_str()));
        end = whole.end();
    }
    pieces.push(Piece::Own(&text[end..]));
    pieces
}

/// A number written in Spanish, `1.234,5`, and how many decimals it has.
pub fn number(written: &str) -> Option<(Decimal, u32)> {
    let written = written.trim_end_matches(['.', ',']);
    let (whole, decimals) = written.split_once(',').unwrap_or((written, ""));
    let mut groups = whole.split('.');
    let first = groups.next().unwrap_or_default().trim_start_matches('-');
    let grouped = whole.contains('.');
    let shaped = (!grouped || first.len() <= 3)
        && groups.all(|group| group.len() == 3)
        && decimals.bytes().all(|b| b.is_ascii_digit());
    let decimals = if decimals.is_empty() { "0" } else { decimals };
    let places = if written.contains(',') { decimals.len() as u32 } else { 0 };
    let plain = format!("{}.{decimals}", whole.replace('.', ""));
    Some((plain.parse().ok()?, places)).filter(|_| shaped)
}

/// Everything that some results say.
#[derive(Default)]
pub struct Said<'a> {
    pub texts: HashSet<&'a str>,
    pub numbers: Vec<Decimal>,
    pub dates: HashSet<String>,
    relations: HashSet<String>,
}

impl<'a> Said<'a> {
    pub fn of(cited: impl IntoIterator<Item = &'a Draft>) -> Self {
        let mut said = Self::default();
        for item in cited {
            said.texts.insert(&item.label);
            said.texts.extend(item.period.as_deref());
            said.texts.extend(item.geography.as_ref().map(|place| place.name.as_str()));
            said.dates.extend(item.event_date.map(|day| day.to_string()));
            if let Some(entity) = &item.entity {
                said.texts.insert(&entity.label);
                said.texts.extend(entity.identifier.as_deref());
            }
            if let Some(relation) = &item.relation {
                said.texts.extend([&*relation.source_label, &*relation.target_label]);
                said.relations.insert(relation.key());
            }
            for fact in &item.facts {
                let Some(value) = fact.value.as_deref() else { continue };
                match fact.kind {
                    FactKind::Number => said.numbers.extend(fact.decimal()),
                    FactKind::Date => drop(said.dates.insert(value.to_owned())),
                    FactKind::Text | FactKind::Flag => drop(said.texts.insert(value)),
                }
            }
        }
        said
    }

    /// Whether some result has this number, given in units of `scale`. A rounded number stands
    /// for the one it was rounded from.
    pub fn has(&self, (value, places): (Decimal, u32), scale: Decimal) -> bool {
        self.numbers.iter().any(|known| {
            let known = known / scale;
            known.round_dp(places) == value
                || known.round_dp_with_strategy(places, MidpointAwayFromZero) == value
        })
    }
}

/// Whether some results say everything that a sentence says.
pub fn holds(text: &str, relations: &[String], cited: &[&Draft]) -> bool {
    let said = Said::of(cited.iter().copied());
    let quoted = QUOTED.captures_iter(text).all(|found| said.texts.contains(&found[1]));
    let rest = QUOTED.replace_all(text, " ");
    let dated = DATE.find_iter(&rest).all(|found| said.dates.contains(found.as_str()));
    let rest = DATE.replace_all(&rest, " ");
    !cited.is_empty()
        && relations.iter().all(|relation| said.relations.contains(relation))
        && quoted
        && dated
        && NUMBER
            .find_iter(&rest)
            .all(|found| number(found.as_str()).is_some_and(|n| said.has(n, Decimal::ONE)))
}
