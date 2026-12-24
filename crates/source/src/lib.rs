//! What every reader of a public source goes through: whether operators keep the source open
//! and whether the workspace still has units to spend.
//!
//! Readers call [`capability::require`] before and after they read. Work that costs units calls
//! [`usage::admit`] first and [`usage::record`] when it ends, in the same transaction that
//! claims or finishes the work.

pub mod capability;
pub mod usage;

use traza_web::{App, Routes};

pub fn routes() -> Routes {
    Routes::new()
}

pub fn install(app: App) -> App {
    app
}
