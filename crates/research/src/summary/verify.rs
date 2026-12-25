//! Nothing is said that the results do not say. Every quoted text, number, date and relation of
//! a sentence has to be in the results it cites, whoever wrote the sentence.

use std::{collections::HashSet, sync::LazyLock};

use regex::Regex;
use rust_decimal::Decimal;

use super::Claim;
use crate::observe::{FactKind, Observation};

static QUOTED: LazyLock<Regex> = LazyLock::new(|| rule("«([^«»]{1,500})»"));
static DATE: LazyLock<Regex> = LazyLock::new(|| rule(r"\b[0-9]{4}-[0-9]{2}-[0-9]{2}\b"));
static NUMBER: LazyLock<Regex> = LazyLock::new(|| rule(r"-?[0-9][0-9.,]*"));

fn rule(pattern: &str) -> Regex {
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

/// Everything that some results say.
#[derive(Default)]
struct Said<'a> {
    texts: HashSet<&'a str>,
    numbers: Vec<Decimal>,
    dates: HashSet<String>,
    relations: HashSet<String>,
}

impl<'a> Said<'a> {
    fn of(cited: &[&'a Observation]) -> Self {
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

    /// Whether some result has this number, written in Spanish: `1.234,5`. A rounded number
    /// stands for the one it was rounded from.
    fn number(&self, written: &str) -> bool {
        let written = written.trim_end_matches(['.', ',']);
        let (whole, decimals) = written.split_once(',').unwrap_or((written, ""));
        let mut groups = whole.split('.');
        let first = groups.next().unwrap_or_default().trim_start_matches('-');
        let grouped = whole.contains('.');
        let shaped = (!grouped || first.len() <= 3)
            && groups.all(|group| group.len() == 3)
            && decimals.bytes().all(|b| b.is_ascii_digit());
        let plain = format!(
            "{}.{}",
            whole.replace('.', ""),
            if decimals.is_empty() { "0" } else { decimals }
        );
        let places = decimals.len() as u32;
        shaped
            && plain
                .parse::<Decimal>()
                .is_ok_and(|value| self.numbers.iter().any(|known| known.round_dp(places) == value))
    }
}

/// Whether the results it cites say everything that a sentence says.
pub fn holds(claim: &Claim, cited: &[&Observation]) -> bool {
    let said = Said::of(cited);
    let quoted = QUOTED.captures_iter(&claim.text).all(|found| said.texts.contains(&found[1]));
    let rest = QUOTED.replace_all(&claim.text, " ");
    let dated = DATE.find_iter(&rest).all(|found| said.dates.contains(found.as_str()));
    let rest = DATE.replace_all(&rest, " ");
    !cited.is_empty()
        && cited.len() == claim.observation_ids.len()
        && claim.relations.iter().all(|relation| said.relations.contains(relation))
        && quoted
        && dated
        && NUMBER.find_iter(&rest).all(|found| said.number(found.as_str()))
}
