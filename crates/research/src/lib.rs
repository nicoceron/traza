//! Investigations, questions in SQL, the search for other programs and the assistant.

use std::time::Duration;

use traza_web::{App, Routes};

pub mod agent;
mod api;
pub mod attach;
pub mod capability;
mod hooks;
mod keep;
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
mod verify;
mod words;

pub use hooks::Hooks;

use agent::{key::Assistant, work};

/// How often the runs that were left halfway go on.
const ROUND: Duration = Duration::from_secs(5);
/// How often the questions that were left halfway are ended.
const SWEEP: Duration = Duration::from_secs(10);

pub fn routes() -> Routes {
    api::routes().merge(ui::routes())
}

pub fn install(app: App) -> App {
    traza_web::assets::add(ui::ASSETS);
    let assistant = Assistant::new(&app.cfg).unwrap_or_else(|error| panic!("{error}"));
    let app = app.with(assistant).finder(hooks::Saved).keeper(keep::Kept);
    app.job("investigations", ROUND, run::work::rounds).job("assistant", SWEEP, work::forget)
}
