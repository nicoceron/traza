//! Puts every slice together: their pages, their services and the sources they may read.

use traza_cases::Cases;
use traza_web::{App, Routes};

/// Made-up rows of every table that a slice reads.
pub const SAMPLES: &[&[&str]] = &[
    traza_atlas::SAMPLES,
    traza_geo::SAMPLES,
    traza_market::SAMPLES,
    traza_spending::SAMPLES,
    traza_territory::SAMPLES,
];

/// Every address that Traza may read. Nothing else is reachable, not even by mistake.
pub const HOSTS: &[&[&str]] =
    &[traza_geo::acquire::HOSTS, &traza_market::HOSTS, traza_territory::HOSTS];

pub fn routes() -> Routes {
    Routes::new()
        .merge(traza_access::routes())
        .merge(traza_admin::routes())
        .merge(traza_atlas::routes())
        .merge(traza_cases::routes())
        .merge(traza_geo::routes())
        .merge(traza_leave::routes())
        .merge(traza_market::routes())
        .merge(traza_records::routes())
        .merge(traza_reports::routes())
        .merge(traza_research::routes())
        .merge(traza_source::routes())
        .merge(traza_spending::routes())
        .merge(traza_territory::routes())
        .merge(traza_work::routes())
}

/// The search box lists what each slice finds in this order.
pub fn install(app: App) -> App {
    let cases = Cases::new()
        .hook(traza_source::Hooks)
        .hook(traza_market::Hooks)
        .hook(traza_records::Hooks)
        .hook(traza_reports::Hooks)
        .hook(crate::found::Sources)
        .hook(traza_geo::Hooks)
        .hook(traza_territory::Hooks)
        .hook(traza_research::Hooks)
        .hook(traza_work::Hooks);
    let app = traza_cases::install(app, cases);
    let app = traza_access::install(app);
    let app = traza_source::install(app);
    let app = traza_market::install(app);
    let app = traza_records::install(app);
    let app = traza_reports::install(app);
    let app = traza_work::install(app);
    let app = traza_research::install(app);
    let app = traza_territory::install(app);
    let app = traza_spending::install(app);
    let app = traza_geo::install(app);
    let app = traza_atlas::install(app);
    traza_admin::install(app)
}
