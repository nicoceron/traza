//! Private lists, reports, shared copies and their retention.

mod finder;
mod hooks;
pub mod lists;
pub mod tabular;

use traza_web::{App, Routes};

pub use hooks::Hooks;

pub fn routes() -> Routes {
    lists::routes()
}

pub fn install(app: App) -> App {
    app.finder(finder::Lists)
}
