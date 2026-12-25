//! What is inside, in words and figures.
//!
//! The same reading is drawn twice: beside the map, narrow and folded, and alone as tables, for
//! printing and for people who do not use the map.

use chrono::{Months, NaiveDate};
use traza_kit::{Result, fmt, time};
use traza_web::{
    Html, html,
    ui::{self, Tone, cell},
};

use super::{
    figures, map,
    pick::{self, Offers},
    scene::Scene,
    sentences, sources,
    view::{Tab, View},
    words,
};
use crate::{briefs, layers::Layer, manifest::SAMPLE};

/// Facilities listed by name.
pub const LISTED: usize = 20;

/// The part of the page that answers every move of the circle.
pub fn region(scene: &Scene, offers: &Offers, may_keep: bool) -> Result<Html> {
    let narrow = scene.view.tab == Tab::Map;
    let state = narrow.then(|| map::state(scene, offers).to_string());
    Ok(html! {
        div.geo-result.stack id="lectura" data-reading=[state] {
            section {
                h2 tabindex="-1" { (title(scene)) }
                p.big data-say { (finding(scene)) }
                @if scene.first.is_some() { p { (positions(scene)) } }
                (when(scene))
                (totals(scene, narrow)?)
                (actions(scene, may_keep))
            }
            @if !scene.near.is_empty() { (nearest(scene)) }
            @if !scene.is_empty() { (figures::distributions(scene)) }
            @if !scene.around.is_empty() { (around(scene)) }
            (provenance(scene, narrow))
        }
    })
}

/// The main figures of one place or of two. Where there is nothing, the finding already says it.
pub fn totals(scene: &Scene, narrow: bool) -> Result<Html> {
    let layer = Some(scene.view.layer);
    Ok(match &scene.first {
        _ if scene.is_empty() => html! {},
        Some((first, _)) => figures::comparison(layer, &briefs::rows(first, &scene.found)?, narrow),
        None => figures::totals(layer, &scene.found),
    })
}

/// Links that only change this region. Without the map the whole page is loaded again, because
/// its fields have to follow the place too.
pub fn swap(scene: &Scene) -> Option<&'static str> {
    (scene.view.tab == Tab::Map).then_some("#lectura")
}

pub fn title(scene: &Scene) -> String {
    let city = scene.view.layer.city;
    match scene.view.circle() {
        None => format!("Toda la capa, {}", city.name),
        Some(_) if scene.first.is_some() => format!("Dos lugares de {}", city.name),
        Some(_) => pick::whereabouts(city, scene.zone.as_deref()),
    }
}

/// The reading in one sentence, about one place or about what changes between two.
pub fn finding(scene: &Scene) -> String {
    let (layer, found) = (scene.view.layer, &scene.found);
    match &scene.first {
        Some((first, _)) => sentences::contrast(layer, first, found),
        None => sentences::finding(layer, found),
    }
}

/// Where the two places of a comparison are.
pub fn positions(scene: &Scene) -> String {
    let apart = words::apart(scene.view.from.unwrap_or(scene.view.place), scene.view.place);
    let first = scene.first.as_ref().and_then(|(_, zone)| zone.as_ref());
    match first.zip(scene.zone.as_ref()) {
        Some((first, second)) if first == second => {
            format!("{apart} Los dos están en {first}.")
        }
        Some((first, second)) => format!("{apart} A está en {first} y B en {second}."),
        None => apart,
    }
}

/// What the figures are about in time.
fn when(scene: &Scene) -> Html {
    let source = &scene.edition.manifest.source;
    let old = source.content_date.is_some_and(|day| is_old(day, time::today()));
    html! {
        p.muted {
            (words::stop(&words::plain(&source.content_period)))
            @if old { " Puede haber cambiado desde entonces." }
            @if scene.is_sample() { " " (SAMPLE) }
        }
    }
}

/// Content of more than two years ago does not describe the present.
fn is_old(day: NaiveDate, today: NaiveDate) -> bool {
    day.checked_add_months(Months::new(24)).is_some_and(|limit| limit < today)
}

fn actions(scene: &Scene, may_keep: bool) -> Html {
    let view = &scene.view;
    let query = view.query();
    let waiting = view.from.is_some() && scene.first.is_none();
    html! {
        @if waiting {
            (ui::note(Tone::Info, "Este es el lugar A", "Ahora lleva el círculo al lugar B, o búscalo por su nombre. Los dos se leen con el mismo radio y los mismos filtros."))
        }
        div.row {
            @if may_keep && !waiting {
                a.btn.main href={ "/geo/guardar?" (query) } { "Guardar en un caso" }
            }
            @if view.from.is_some() {
                a.btn href=(view.compared_from(None).address()) data-swap=[swap(scene)] {
                    "Dejar de comparar"
                }
            } @else if !view.whole {
                a.btn href=(view.compared_from(Some(view.place)).address()) data-swap=[swap(scene)] {
                    "Comparar con otro lugar"
                }
            }
            @if scene.is_empty() { (instead(view, swap(scene))) }
            a.btn.quiet href={ "/geo/datos.csv?" (query) } data-file { "Descargar los datos" }
        }
    }
}

/// What else to read where nothing was found. The fields of the filters are not part of the
/// reading, so taking them off loads the page again.
fn instead(view: &View, swap: Option<&'static str>) -> Html {
    html! {
        @if let Some(all) = view.unfiltered() { a.btn href=(all.address()) { "Quitar los filtros" } }
        @if !view.whole {
            a.btn href=(view.everywhere().address()) data-swap=[swap] { "Leer toda la capa" }
        }
    }
}

/// Names of the two places of a comparison, which may be the same.
pub fn places(scene: &Scene) -> [String; 2] {
    let first = scene.first.as_ref().and_then(|(_, zone)| zone.as_deref());
    let city = scene.view.layer.city;
    [first, scene.zone.as_deref()].map(|zone| pick::whereabouts(city, zone))
}

fn nearest(scene: &Scene) -> Html {
    html! {
        section {
            h2 { "Lo más cercano" }
            ol.geo-near {
                @for (named, metres) in scene.near.iter().take(LISTED) {
                    li {
                        a href=(scene.view.at(named.place).address()) data-swap=[swap(scene)] { (named.name) }
                        span.muted { (named.kind) ", a " (words::distance(*metres)) }
                    }
                }
            }
            @if scene.near.len() > LISTED {
                p.muted {
                    "Son los " (LISTED) " más cercanos al centro, de "
                    (fmt::int(scene.near.len() as i64)) " que hay en el círculo."
                }
            }
        }
    }
}

/// The same corner seen by the other layers.
fn around(scene: &Scene) -> Html {
    let compared = scene.first.is_some();
    let link = |layer: &'static Layer| {
        html! { a href=(scene.view.on(layer).address()) { (layer.name) } }
    };
    html! {
        section {
            h2 { @if compared { "En estos mismos lugares" } @else { "En este mismo círculo" } }
            @if compared {
                (ui::table(["Capa", "A", "B"]).compact().rows(scene.around.iter().map(|other| vec![
                    cell(link(other.layer)),
                    cell(other.first.as_deref().unwrap_or("Sin dato")),
                    cell(other.here.as_str()),
                ])))
            } @else {
                (ui::facts_lines(scene.around.iter().map(|other| {
                    (link(other.layer), html! { (other.here) })
                })))
            }
            p.muted { "Cada cifra sale de su propia capa. Ábrela para ver su fuente y su fecha." }
        }
    }
}

fn provenance(scene: &Scene, folded: bool) -> Html {
    let method = Some(scene.found.method.as_str());
    let facts = sources::facts(&scene.edition.manifest, method);
    let title = "Cómo se leyó y de dónde sale";
    if folded {
        ui::more(title, facts)
    } else {
        html! { section { h2 { (title) } (facts) } }
    }
}
