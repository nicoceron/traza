//! Private lists: companies and people a workspace keeps under review for its own reasons.
//!
//! A list only finds candidates. It never clears anyone, its entries never leave the workspace
//! and a case keeps only what it found.

mod api;
mod columns;
mod commands;
pub mod erasure;
pub mod in_cases;
pub mod intake;
pub mod matching;
pub mod model;
pub mod purge;
mod reading;
mod search;
pub mod store;
mod text;
mod transfer;
pub mod ui;
mod writing;

use chrono::NaiveDate;
use traza_kit::At;
use traza_web::Routes;

pub use api::compare;
pub use columns::{Prepared, prepare};
pub use commands::{change, create, edit, operation};
pub use matching::{Match, Subject, check};
pub use search::named;
pub use transfer::{export, import, plan, preview};

pub fn routes() -> Routes {
    api::routes().merge(ui::routes())
}

/// The day that the rules of a list count. It is the one in Greenwich, as every comparison
/// already stored says, so the pages must not use the one in Colombia.
fn today() -> NaiveDate {
    At::now().date()
}
