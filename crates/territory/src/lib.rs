//! Places, indicators, surveys, briefs and scenarios.

mod api;
mod brief;
mod dane;
mod data;
mod estimates;
mod labels;
pub mod places;
pub mod profile;
mod recipes;
mod surveys;

use traza_cases::Hook;
use traza_web::{App, Routes};

/// Made-up rows for the tables this slice reads.
pub const SAMPLES: &[&str] = &[];

pub fn routes() -> Routes {
    Routes::new().merge(api::routes())
}

pub fn install(app: App) -> App {
    app
}

/// What statistics add to a case.
pub struct Hooks;

impl Hook for Hooks {}
