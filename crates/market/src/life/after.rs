//! What changed after signing, over many contracts at once.

use std::collections::HashSet;

use rust_decimal::Decimal;
use traza_kit::Result;
use traza_net::Evidence;
use traza_web::App;

use super::{About, Change, Pause, Stop, changes, pauses, stops};
use crate::contracts::Contract;

/// Contracts that are looked at.
const MOST: usize = 300;

traza_kit::choice! {
    /// Ways in which a contract ends up being another one.
    pub enum Shift {
        Longer = "plazo" => "Más plazo",
        Dearer = "dinero" => "Más dinero",
        Stopped = "suspension" => "Suspendidos",
    }
}

/// What the sources say about the contracts that were looked at.
#[derive(Debug, Clone, Default)]
pub struct After {
    /// The ones that were looked at.
    seen: HashSet<String>,
    changes: About<Change>,
    pauses: About<Pause>,
}

/// Reads what happened to the first of some contracts, by their numbers.
pub async fn after(app: &App, mut ids: Vec<String>) -> Result<After> {
    ids.truncate(MOST);
    let (changes, pauses) = tokio::try_join!(changes(app, &ids), pauses(app, &ids))?;
    Ok(After { seen: ids.into_iter().collect(), changes, pauses })
}

impl After {
    pub fn evidence(&self) -> impl Iterator<Item = &Evidence> {
        self.changes.evidence.iter().chain(&self.pauses.evidence)
    }

    /// How many contracts were looked at.
    pub fn seen(&self) -> usize {
        self.seen.len()
    }

    pub fn knows(&self, contract: &Contract) -> bool {
        self.seen.contains(&contract.id)
    }

    /// Changes of a contract, the oldest first.
    pub fn changes(&self, contract: &Contract) -> &[Change] {
        self.changes.get(&contract.id)
    }

    /// Times that a contract stopped.
    pub fn stops(&self, contract: &Contract) -> Vec<Stop> {
        stops(self.pauses.get(&contract.id))
    }

    fn approved(&self, contract: &Contract) -> impl Iterator<Item = &Change> {
        self.changes(contract).iter().filter(|change| change.approved.is_some())
    }

    /// Days that were added to a contract. Some only appear in the contract itself.
    pub fn days(&self, contract: &Contract) -> i64 {
        let approved: i64 = self.approved(contract).map(|change| change.days.max(0)).sum();
        approved.max(contract.row.integer("dias_adicionados").unwrap_or_default())
    }

    /// Money that was added to a contract.
    pub fn value(&self, contract: &Contract) -> Decimal {
        self.approved(contract).map(|change| change.value.max(Decimal::ZERO)).sum()
    }

    pub fn has(&self, contract: &Contract, shift: Shift) -> bool {
        match shift {
            Shift::Longer => self.days(contract) > 0,
            Shift::Dearer => !self.value(contract).is_zero(),
            Shift::Stopped => !self.stops(contract).is_empty(),
        }
    }

    /// Those that changed in one way.
    pub fn with<'a>(&'a self, contracts: &'a [Contract], shift: Shift) -> Vec<&'a Contract> {
        contracts.iter().filter(|contract| self.has(contract, shift)).collect()
    }
}
