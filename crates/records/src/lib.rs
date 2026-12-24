//! Documents, values read from them, requests to counterparties and ownership.

use traza_web::{App, Routes};

pub fn routes() -> Routes {
    Routes::new()
}

pub fn install(app: App) -> App {
    app
}
