//! How much public money each municipality, department and public body commits and pays, on what,
//! and with which contracts.
//!
//! The amounts are the ones every body reports to the Contraloría. Traza never estimates them: it
//! adds up the expenses of the last level and checks the sum against the total of the same report.

mod bodies;
mod body;
mod detail;
mod finder;
pub mod followed;
mod history;
mod money;
mod nation;
mod period;
mod projects;
mod sectors;
mod ui;
mod words;

use traza_web::{App, Routes};

/// Made-up rows with the columns of the real tables.
pub const SAMPLES: &[&str] = &[
    include_str!("../sample/spending.json"),
    include_str!("../sample/projects.json"),
    include_str!("../sample/bodies.json"),
];

pub fn routes() -> Routes {
    ui::routes()
}

pub fn install(app: App) -> App {
    app.finder(finder::Money)
}
