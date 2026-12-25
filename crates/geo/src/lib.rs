//! City layers, vector tiles, hexagons and what a selection contains.

pub mod acquire;
mod address;
mod api;
pub mod briefs;
pub mod builder;
pub mod catalog;
mod drawing;
mod grid;
mod ground;
mod hexagons;
pub mod layers;
pub mod manifest;
mod recent;
pub mod selection;
pub mod service;
mod shape;
mod store;
mod tile;
mod values;

use std::time::Duration;

use traza_web::{App, Routes};

use crate::service::Geo;

pub fn routes() -> Routes {
    api::routes()
}

/// Adds the layers to the application. Every day their files are compared with their digests.
pub fn install(app: App) -> App {
    app.with(Geo::default()).job("geo-prove", Duration::from_secs(24 * 3600), |app| async move {
        app.get::<Geo>().prove(&app)
    })
}
