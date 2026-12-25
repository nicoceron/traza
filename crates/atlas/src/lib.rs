//! The Atlas: every table and service the State publishes, what each column means, what joins
//! with what, and how each would be brought here.

pub mod about;
mod api;
pub mod asset;
pub mod atlas;
pub mod browse;
pub mod class;
pub mod column;
pub mod convert;
pub mod hub;
pub mod layer;
pub mod model;
pub mod phrase;
pub mod plan;
pub mod portal;
pub mod relief;
pub mod search;
pub mod source;
pub mod table;
pub mod terms;
pub mod title;
mod ui;
pub mod words;

use traza_web::{App, Routes};

/// Made-up rows of a few tables, to see how their values arrive.
pub const SAMPLES: &[&str] = &[
    include_str!("../sample/food.json"),
    include_str!("../sample/gas.json"),
    include_str!("../sample/cooperatives.json"),
];

/// Pages and operations of the catalogue.
pub fn routes() -> Routes {
    api::routes().merge(ui::routes())
}

/// Adds the sources to the search of the whole application and starts to read the catalogue, so
/// that the first person who opens it does not wait.
pub fn install(app: App) -> App {
    traza_web::assets::add(ui::ASSETS);
    std::thread::spawn(atlas::atlas);
    app.finder(ui::Sources)
}
