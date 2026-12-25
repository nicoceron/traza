//! Private lists, reports, shared copies and their retention.

use std::time::Duration;

mod covered;
mod files;
mod finder;
mod hooks;
pub mod issued;
mod keep;
pub mod lists;
mod paper;
pub mod retention;
pub mod shares;
pub mod tabular;
mod ui;

use traza_web::{App, Routes};

pub use hooks::Hooks;

pub fn routes() -> Routes {
    lists::routes()
        .merge(issued::api::routes())
        .merge(covered::api::routes())
        .merge(shares::api::routes())
        .merge(retention::api::routes())
        .merge(ui::routes())
}

pub fn install(app: App) -> App {
    let every = Duration::from_secs(60);
    app.finder(finder::Lists).keeper(keep::Kept).job("reports", every, issued::finish).job(
        "report-removals",
        every,
        retention::finish,
    )
}
