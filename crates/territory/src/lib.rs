//! Places, indicators, surveys, briefs and scenarios.

mod anda;
mod anomalies;
pub mod answers;
mod api;
mod brief;
mod dane;
mod data;
mod estimates;
mod hooks;
mod labels;
mod measures;
mod metrics;
pub mod places;
pub mod profile;
mod questions;
pub mod recipes;
mod scenario;
mod surveys;
mod ui;

use std::time::Duration;

use traza_web::{App, Routes};

pub use brief::digital;
pub use hooks::Hooks;
pub use ui::map;

/// What this slice reads besides the portal of open data.
pub const HOSTS: &[&str] = &[anda::HOST];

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

/// Adds places to the search box and keeps a copy of the catalogue of surveys where complete
/// downloads are allowed.
pub fn install(app: App) -> App {
    let every = Duration::from_secs(6 * 3600);
    app.finder(hooks::Places).job("catálogo de encuestas del DANE", every, anda::keep_copy)
}

/// An address with its parameters written safely.
pub(crate) fn address(path: &str, pairs: &[(&str, &str)]) -> String {
    let query = url::form_urlencoded::Serializer::new(String::new()).extend_pairs(pairs).finish();
    if query.is_empty() { path.to_owned() } else { format!("{path}?{query}") }
}
