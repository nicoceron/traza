//! Pages about the application itself. Everything else belongs to a slice.

mod copies;
mod data;
mod home;
mod settings;

use traza_web::{App, Routes};

pub fn routes() -> Routes {
    Routes::new()
        .merge(home::routes())
        .merge(data::routes())
        .merge(copies::routes())
        .merge(settings::routes())
}

pub fn install(app: App) -> App {
    app
}
