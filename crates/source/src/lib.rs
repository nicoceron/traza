//! What every reader of a public source goes through: whether operators keep the source open
//! and whether the workspace still has units to spend.
//!
//! Readers call [`capability::require`] before and after they read. Work that costs units calls
//! [`usage::admit`] first and [`usage::record`] when it ends, in the same transaction that
//! claims or finishes the work.

pub mod adoption;
mod api;
pub mod aspects;
pub mod budget;
pub mod capability;
pub mod catalog;
pub mod check;
pub mod compare;
pub mod contract;
pub mod decision;
mod find;
pub mod impact;
pub mod incident;
pub mod layer;
pub mod ledger;
pub mod meaning;
pub mod month;
pub mod operations;
pub mod probe;
pub mod reader;
pub mod record;
pub mod runtime;
pub mod summary;
mod ui;
pub mod usage;
pub mod version;

use std::{collections::BTreeSet, time::Duration};

use traza_cases::{Hook, work::Revision};
use traza_db::Tx;
use traza_kit::Result;
use traza_web::{App, Routes};

/// How often stored copies are compared with what their readers expect.
const WATCH: Duration = Duration::from_secs(600);

/// What a case knows about its sources.
pub struct Hooks;

impl Hook for Hooks {
    fn blocked(&self, tx: &Tx, work: &Revision) -> Result<BTreeSet<String>> {
        impact::blocked(tx, work)
    }
}

pub fn routes() -> Routes {
    api::routes().merge(ui::routes())
}

pub fn install(app: App) -> App {
    app.finder(find::Find).job("source-monitor", WATCH, check::watch)
}
