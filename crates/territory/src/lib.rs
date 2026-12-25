//! Places, indicators, surveys, briefs and scenarios.

mod anomalies;
mod answers;
mod api;
mod brief;
mod dane;
mod data;
mod estimates;
mod labels;
mod measures;
mod metrics;
pub mod places;
pub mod profile;
mod questions;
mod recipes;
mod scenario;
mod surveys;
mod ui;

use traza_cases::{Hook, work::Evidence};
use traza_web::{App, Html, Routes};

/// Made-up rows for the tables this slice reads.
pub const SAMPLES: &[&str] = &[
    include_str!("../sample/crops.json"),
    include_str!("../sample/tourism.json"),
    include_str!("../sample/survey-studies.json"),
    include_str!("../sample/survey-variables.json"),
];

pub fn routes() -> Routes {
    Routes::new().merge(api::routes()).merge(ui::routes())
}

pub fn install(app: App) -> App {
    app
}

/// An address with its parameters written safely.
pub(crate) fn address(path: &str, pairs: &[(&str, &str)]) -> String {
    let query = url::form_urlencoded::Serializer::new(String::new()).extend_pairs(pairs).finish();
    if query.is_empty() { path.to_owned() } else { format!("{path}?{query}") }
}

/// What statistics add to a case.
pub struct Hooks;

impl Hook for Hooks {
    fn show(&self, evidence: &Evidence) -> Option<Html> {
        ui::saved::draw(evidence)
    }
}
