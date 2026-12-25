//! What was read to answer a question. Every record has a short name, and an answer can only
//! cite these.

use std::{collections::HashMap, fmt::Write};

use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use traza_cases::folder::{Proof, ProofKind};
use traza_kit::{Error, Result, Str, digest, fmt::dec, time};

use super::ROWS;
use crate::{
    observe::{self, Draft, Fact, FactKind, Kind, SAMPLE},
    words::{self, source, technical},
};

/// Letters that one reader may put in front of the model.
const SHOWN: usize = 24_000;

/// Something that a reader found.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Found {
    pub proof: ProofKind,
    /// The file it was read from. When its text is erased, so is this.
    #[serde(default)]
    pub document_id: Option<String>,
    pub draft: Draft,
}

impl Found {
    pub fn new(proof: ProofKind, draft: Draft) -> Self {
        Self { proof, document_id: None, draft }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Record {
    /// `r1`, `r2`… in the order they were read.
    pub record_id: String,
    #[serde(flatten)]
    pub found: Found,
}

impl std::ops::Deref for Record {
    type Target = Draft;

    fn deref(&self) -> &Draft {
        &self.found.draft
    }
}

/// How other programs cite a record.
pub fn evidence_id(run: &str, record: &str) -> String {
    format!("evidence_{run}_{record}")
}

impl Record {
    pub fn evidence(&self, run: &str) -> Result<Proof> {
        let text = |text: String| Str::new(text).map_err(Error::internal);
        let own = matches!(self.kind, Kind::Case | Kind::Page);
        let place = &self.locator;
        Ok(Proof {
            evidence_id: text(evidence_id(run, &self.record_id))?,
            evidence_type: self.found.proof,
            object_id: place.record.clone(),
            source_revision_id: Some(text(place.source_revision.clone())?),
            label: self.label.clone(),
            access_class: if own { "TENANT_PRIVATE" } else { "PUBLIC" }.into(),
            as_of: Some(place.retrieved_at),
            uri: place.source_url.clone(),
        })
    }
}

#[derive(Default)]
pub struct Desk {
    records: Vec<Record>,
    /// Where each one is, by what it says.
    seen: HashMap<String, usize>,
}

/// What the model gets to read of some results.
pub struct Shown {
    pub text: String,
    pub records: usize,
}

impl Desk {
    pub fn get(&self, id: &str) -> Option<&Record> {
        let at: usize = id.strip_prefix('r')?.parse().ok()?;
        self.records.get(at.checked_sub(1)?)
    }

    pub fn all(&self) -> &[Record] {
        &self.records
    }

    pub fn full(&self) -> bool {
        self.records.len() >= ROWS
    }

    /// Puts on the desk the results that fit, and writes them with their names.
    pub fn put(&mut self, found: Vec<Found>) -> Result<Shown> {
        let drafts = self.records.iter().map(|record| &record.found.draft);
        if observe::mixed(drafts.chain(found.iter().map(|found| &found.draft))) {
            return Err(Error::policy(
                "AGENT_DATA_MIXED",
                "Eso no se puede juntar con lo que ya leíste: unos datos son de ejemplo y otros no.",
            ));
        }
        let total = found.len();
        let mut shown = Shown { text: String::new(), records: 0 };
        let (mut origin, mut cautions) = (String::new(), Vec::new());
        for one in found {
            let place = format!("Fuente: {}\n", origin_of(&one.draft));
            let head = if place == origin { "" } else { place.as_str() };
            let print = digest(&(&one.draft.kind, &one.draft.label, &one.draft.facts, &place));
            let known = self.seen.get(&print).copied();
            let at = known.unwrap_or(self.records.len());
            let text = format!("{head}{}", written(at + 1, &one.draft));
            if shown.text.len() + text.len() > SHOWN || (known.is_none() && self.full()) {
                break;
            }
            shown.text.push_str(&text);
            shown.records += 1;
            for caution in &one.draft.limitations {
                // The first message already says it.
                if caution != SAMPLE && !cautions.contains(caution) {
                    cautions.push(caution.clone());
                }
            }
            if known.is_none() {
                self.seen.insert(print, at);
                self.records.push(Record { record_id: format!("r{}", at + 1), found: one });
            }
            origin = place;
        }
        if shown.records < total {
            let left = total - shown.records;
            let _ = writeln!(shown.text, "Hay {left} más que no caben. Pide algo más preciso.");
        }
        if !cautions.is_empty() {
            let _ = writeln!(shown.text, "Ten en cuenta: {}", cautions.join(" "));
        }
        Ok(shown)
    }
}

fn origin_of(draft: &Draft) -> String {
    let place = &draft.locator;
    let read = time::date(place.retrieved_at.local_date());
    format!("{}, leída el {read}", source(&place.source_id).0)
}

/// A record in a few lines. Only figures carry the name of their field, to calculate with them.
fn written(number: usize, draft: &Draft) -> String {
    let mut text = format!("[r{number}] {}: {}\n", draft.kind.label(), draft.label);
    if let Some(entity) = &draft.entity {
        let scheme = entity.identifier_scheme.as_deref().unwrap_or("Identificación");
        let number = entity.identifier.as_ref().map(|number| format!("{scheme} {number}"));
        let name = Some(&entity.label).filter(|name| **name != draft.label).cloned();
        let said: Vec<String> = name.into_iter().chain(number).collect();
        if !said.is_empty() {
            let _ = writeln!(text, "  {}: {}", entity.kind.label(), said.join(", "));
        }
    }
    let named = |fact: &&Fact| {
        draft.entity.as_ref().is_some_and(|entity| fact.value.as_ref() == Some(&entity.label))
    };
    let facts = draft.facts.iter().filter(|fact| !technical(&fact.field) && !named(fact));
    for fact in facts {
        let Some(value) = value(fact) else { continue };
        let field = if fact.kind == FactKind::Number {
            format!(" ({})", fact.field)
        } else {
            String::new()
        };
        let _ = writeln!(text, "  {}{field}: {value}", fact.label);
    }
    let place = draft.geography.as_ref().map(|place| place.name.as_str());
    let parts = [("Departamento", place), ("Periodo", draft.period.as_deref())];
    for (name, part) in parts {
        if let Some(part) = part {
            let _ = writeln!(text, "  {name}: {part}");
        }
    }
    text
}

/// The value of a fact, with every decimal that a figure has.
fn value(fact: &Fact) -> Option<String> {
    let Some(number) = fact.decimal().map(|number| number.normalize()) else {
        return words::value(fact);
    };
    if fact.field.ends_with("year") {
        return Some(number.to_string());
    }
    let written = exact(number);
    Some(match fact.unit.as_deref() {
        Some("COP") => format!("$ {written}"),
        Some(unit) => format!("{written} {unit}"),
        None => written,
    })
}

fn exact(number: Decimal) -> String {
    dec(number, number.scale())
}
