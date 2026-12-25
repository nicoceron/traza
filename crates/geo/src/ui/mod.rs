//! The map, the same reading without it and the list of layers.

mod brief;
mod cells;
mod download;
mod figures;
mod keep;
mod labels;
mod layers;
mod legend;
mod map;
mod panel;
mod pending;
mod pick;
mod reading;
mod scene;
mod sentences;
mod sources;
pub mod view;
mod words;

pub use brief::Hooks;

use traza_kit::Result;
use traza_web::{Caller, Html, Out, Page, Routes, axum::extract::RawQuery, html, ui::Section};

use self::{
    pick::Offers,
    scene::Scene,
    view::{Asked, Tab, View},
};
use crate::{
    api::READ,
    layers::{CITIES, City, Layer},
    service::Standing,
};

/// Files the pages load, besides those of the application.
pub const ASSETS: &[(&str, &[u8])] = &[
    ("geo.css", include_bytes!("../../assets/geo.css")),
    ("geo.js", include_bytes!("../../assets/geo.js")),
    ("geo-circle.js", include_bytes!("../../assets/geo-circle.js")),
    ("geo-ground.js", include_bytes!("../../assets/geo-ground.js")),
    ("geo-map.js", include_bytes!("../../assets/geo-map.js")),
    ("geo-parts.js", include_bytes!("../../assets/geo-parts.js")),
    ("geo-style.js", include_bytes!("../../assets/geo-style.js")),
    ("geo-tip.js", include_bytes!("../../assets/geo-tip.js")),
    ("outlines.json", include_bytes!("../../assets/outlines.json")),
    ("maplibre-gl.mjs", include_bytes!("../../assets/maplibre-gl.mjs")),
    ("maplibre-gl-shared.mjs", include_bytes!("../../assets/maplibre-gl-shared.mjs")),
    ("maplibre-gl-worker.mjs", include_bytes!("../../assets/maplibre-gl-worker.mjs")),
    ("maplibre-license.txt", include_bytes!("../../assets/maplibre-license.txt")),
];

pub fn routes() -> Routes {
    Routes::new()
        .page("/geo", open)
        .page("/geo/hexagonos", cells::hexagons)
        .page("/geo/nombres/{city}", cells::names)
        .page("/geo/datos.csv", download::csv)
        .merge(keep::routes())
}

async fn open(caller: Caller, RawQuery(query): RawQuery) -> Out<Page> {
    caller.require(READ)?;
    let asked = Asked::read(query.as_deref());
    let offers = Offers::read(&caller)?;
    let tab = asked.tab();
    if tab == Tab::Layers {
        return Ok(layers::page(&caller, &asked, &offers)?);
    }
    let view = match readable(&offers, &asked, tab) {
        Ok(view) => view,
        Err(page) => return Ok(*page),
    };
    let scene = Scene::read(&caller, &offers, view).await?;
    let may_keep = caller.can("case:create");
    Ok(match tab {
        Tab::Map => sheet(&scene, &offers, may_keep)?,
        _ => tables(&scene, &offers, may_keep)?,
    })
}

/// The view that an address asks for, or the page that says why it cannot be read.
fn readable(offers: &Offers, asked: &Asked, tab: Tab) -> std::result::Result<View, Box<Page>> {
    let offer = offers
        .choose(asked)
        .map_err(|why| Box::new(missing(offers, tab, why.city(), None, pick::nothing(&why))))?;
    let layer = offer.layer;
    let view = View::read(asked, layer);
    if let Standing::Down(why) = &offer.standing {
        let why = pick::down(why, Some(layer));
        return Err(Box::new(missing(offers, tab, Some(layer.city), Some(&view), why)));
    }
    Ok(view)
}

fn named(layer: &Layer) -> String {
    format!("{}, {}", layer.name, layer.city.name)
}

/// The map on one side, and on the other what it says.
fn sheet(scene: &Scene, offers: &Offers, may_keep: bool) -> Result<Page> {
    let view = &scene.view;
    let (layer, city) = (view.layer, view.layer.city);
    Ok(Page::new(named(layer), Section::Map)
        .no_heading()
        .style("geo.css")
        .script("geo.js")
        .origin(sources::origin(&scene.edition.manifest))
        .origins(sources::drawing())
        .body(html! {
            div.geo {
                div.geo-top {
                    h1 tabindex="-1" { "Mapa de " (city.name) }
                    (pick::tabs(city, Some(view), Tab::Map))
                    (pick::controls(offers, city, Some(view), Tab::Map))
                    (panel::search(scene, offers))
                }
                (map::stage(scene, offers))
                div.geo-read {
                    (panel::controls(scene))
                    (reading::region(scene, offers, may_keep)?)
                }
            }
        }))
}

/// The same reading in words and tables.
fn tables(scene: &Scene, offers: &Offers, may_keep: bool) -> Result<Page> {
    let view = &scene.view;
    let (layer, city) = (view.layer, view.layer.city);
    Ok(Page::new(named(layer), Section::Map)
        .lead("Lo mismo que dice el mapa, en palabras y en tablas.")
        .actions(html! { button.btn type="button" data-print { "Imprimir esta lectura" } })
        .style("geo.css")
        .origin(sources::origin(&scene.edition.manifest))
        .body(html! {
            (pick::tabs(city, Some(view), Tab::Table))
            div.geo-choose {
                (pick::controls(offers, city, Some(view), Tab::Table))
                (panel::search(scene, offers))
                (panel::controls(scene))
            }
            (reading::region(scene, offers, may_keep)?)
        }))
}

/// The page when there is no layer to read. The rest of the controls keep working.
fn missing(
    offers: &Offers,
    tab: Tab,
    city: Option<&'static City>,
    view: Option<&View>,
    why: Html,
) -> Page {
    let city = city.or_else(|| offers.cities().next()).unwrap_or(&CITIES[0]);
    Page::new(format!("Mapa de {}", city.name), Section::Map).style("geo.css").body(html! {
        (pick::tabs(city, view, tab))
        div.geo-choose { (pick::controls(offers, city, view, tab)) }
        (why)
    })
}
