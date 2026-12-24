//! Portfolios, batches, watches, changes and webhooks.

use traza_web::{App, Routes};

pub fn routes() -> Routes {
    Routes::new()
}

pub fn install(app: App) -> App {
    app
}
