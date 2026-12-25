//! City layers, vector tiles, hexagons and what a selection contains.

pub mod acquire;
mod address;
mod api;
pub mod briefs;
pub mod builder;
pub mod catalog;
mod drawing;
mod finder;
mod grid;
mod ground;
mod hexagons;
pub mod layers;
pub mod manifest;
mod names;
mod recent;
pub mod selection;
pub mod service;
mod shape;
mod store;
mod tile;
mod ui;
mod values;

use std::time::Duration;

use traza_web::{App, Routes, assets};

use crate::service::Geo;

pub use ui::Hooks;

/// Two invented neighbourhoods, one over Bogotá and one over Medellín, with every kind of layer.
/// `examples/sample` writes them.
pub const SAMPLES: &[&str] = &[
    include_str!("../sample/geo-bogota-population-upz-2026.json"),
    include_str!("../sample/geo-bogota-census-2018.json"),
    include_str!("../sample/geo-bogota-buildings.json"),
    include_str!("../sample/geo-bogota-crashes.json"),
    include_str!("../sample/geo-bogota-land-value-2026.json"),
    include_str!("../sample/geo-bogota-land-use-2026.json"),
    include_str!("../sample/geo-bogota-stratification.json"),
    include_str!("../sample/geo-bogota-hazard-flood.json"),
    include_str!("../sample/geo-bogota-hazard-ponding.json"),
    include_str!("../sample/geo-bogota-hazard-landslide.json"),
    include_str!("../sample/geo-bogota-hazard-torrential.json"),
    include_str!("../sample/geo-bogota-facilities-2025.json"),
    include_str!("../sample/geo-medellin-census-2018.json"),
    include_str!("../sample/geo-layers.json"),
];

pub fn routes() -> Routes {
    api::routes().merge(ui::routes())
}

/// Adds the layers to the application. Every day their files are compared with their digests.
pub fn install(app: App) -> App {
    assets::add(ui::ASSETS);
    let day = Duration::from_secs(24 * 3600);
    app.with(Geo::default())
        .finder(finder::Places)
        .job("geo-prove", day, |app| async move { app.get::<Geo>().prove(&app) })
}
