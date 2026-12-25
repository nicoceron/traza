//! Investigations, questions in SQL, the search for other programs and the assistant.

use std::time::Duration;

use traza_web::{App, Routes};

mod api;
pub mod attach;
pub mod capability;
mod hooks;
pub mod observe;
pub mod plan;
pub mod query;
pub mod run;
pub mod search;
mod step;
pub mod store;
pub mod summary;
pub mod topic;
mod ui;
mod words;

pub use hooks::Hooks;

/// How often the runs that were left halfway go on.
const ROUND: Duration = Duration::from_secs(5);

pub fn routes() -> Routes {
    api::routes().merge(ui::routes())
}

pub fn install(app: App) -> App {
    traza_web::assets::add(ui::ASSETS);
    app.finder(hooks::Saved).job("investigations", ROUND, run::work::rounds)
}
