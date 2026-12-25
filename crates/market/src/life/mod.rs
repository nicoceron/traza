//! What happens to a contract after it is signed, as the body registers it in SECOP II: more
//! time or money, stops, guarantees, deliveries and fines.

mod after;
mod changes;
mod fines;
mod guarantees;
mod one;
mod pauses;
mod progress;
mod story;

use std::collections::BTreeMap;

use traza_kit::{Result, text::fold};
use traza_net::{Evidence, Rec, Select, lake::one_of};
use traza_web::App;

pub use after::{After, Shift, after};
pub use changes::{Change, changes};
pub use fines::{Fine, fines, of_accounts as fines_of};
pub use guarantees::{Guarantee, guarantees};
pub use one::{Facts, One, one};
pub use pauses::{Pause, Stop, pauses, stops};
pub use progress::{Delivery, progress};
pub use story::{Event, Kind, Parts, story};

use crate::{
    names::sentence,
    portal::{self, FRESH},
};

/// Contracts that one question names, so that its address stays short.
const BATCH: usize = 150;
/// Most rows of one answer.
const LIMIT: u32 = 10_000;

/// What a table says about some contracts, by contract.
#[derive(Debug, Clone)]
pub struct About<T> {
    pub of: BTreeMap<String, Vec<T>>,
    pub evidence: Vec<Evidence>,
}

impl<T> Default for About<T> {
    fn default() -> Self {
        Self { of: BTreeMap::new(), evidence: Vec::new() }
    }
}

impl<T> About<T> {
    pub fn get(&self, contract: &str) -> &[T] {
        self.of.get(contract).map(Vec::as_slice).unwrap_or_default()
    }

    /// Whether every row arrived.
    pub fn complete(&self) -> bool {
        self.evidence.iter().all(|evidence| evidence.complete)
    }
}

/// Asks a table about some contracts, whose number is in `column`.
async fn about<T>(
    app: &App,
    select: Select,
    column: &str,
    contracts: &[String],
    read: impl Fn(&Rec) -> Option<T>,
) -> Result<About<T>> {
    let mut found = About::default();
    for batch in contracts.chunks(BATCH) {
        let wanted = one_of(column, batch.iter().map(String::as_str));
        let select = select.clone().filter(wanted).asc(column).limit(LIMIT).fresh(FRESH);
        let rows = portal::read(app, &select).await?;
        for row in &rows {
            if let Some((contract, item)) = row.string(column).zip(read(row)) {
                found.of.entry(contract).or_default().push(item);
            }
        }
        found.evidence.push(rows.evidence);
    }
    Ok(found)
}

/// What the body wrote as its reason, unless the text identifies a person.
fn reason(row: &Rec, columns: &[&str]) -> Option<String> {
    let text = columns.iter().find_map(|name| row.known(name))?;
    let plain = fold(text);
    let named = ["cedula", "c.c", "identificad"].iter().any(|word| plain.contains(word));
    (!named && !plain.split_whitespace().any(|word| word == "cc")).then(|| sentence(text))
}
