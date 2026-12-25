//! Pages about the application itself. Everything else belongs to a slice.

mod copies;
mod data;
mod front;
mod home;
mod robots;
mod settings;

use std::sync::Arc;

use traza_access::{plan::plans, sells, ui::BEGIN};
use traza_web::{App, Routes, Welcome};

use crate::supply::{Supplier, Supply};

pub fn routes() -> Routes {
    Routes::new()
        .merge(home::routes())
        .merge(data::routes())
        .merge(copies::routes())
        .merge(settings::routes())
        .merge(robots::routes())
}

/// Opens its public side when the installation sells to anybody.
pub fn install(app: App) -> App {
    if !sells(&app) {
        return app;
    }
    let (_, days) = plans().trial();
    let parts =
        vec![("/entidades", "Entidades"), ("/planes", "Planes"), ("/seguridad", "Seguridad")];
    let real = |app: &App| matches!(app.get::<Arc<Supplier>>().now(), Supply::Live | Supply::Full);
    app.with(Welcome::new(parts, (BEGIN, format!("Probar {days} días")), real))
}
