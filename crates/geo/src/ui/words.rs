//! Numbers, places and names as people write them.

use chrono::NaiveDate;
use traza_kit::{fmt, time};

use crate::{
    ground::{self, Place},
    layers::{Layer, Reading},
    selection::{Distribution, Selection},
};

/// Eight directions, clockwise from the north.
const WINDS: [&str; 8] = [
    "el norte",
    "el nororiente",
    "el oriente",
    "el suroriente",
    "el sur",
    "el suroccidente",
    "el occidente",
    "el noroccidente",
];

/// A number and its unit, which never end up on different lines.
fn joined(value: &str, unit: &str) -> String {
    format!("{value}\u{a0}{unit}")
}

/// `350 m`, `1,5 km`.
pub fn distance(metres: f64) -> String {
    if metres < 1000.0 {
        joined(&fmt::float(metres, 0), "m")
    } else {
        joined(&fmt::float(metres / 1000.0, 2), "km")
    }
}

/// Where the second place of a comparison is from the first one.
pub fn apart(from: Place, to: Place) -> String {
    let east = (to[0] - from[0]) * from[1].to_radians().cos();
    let turn = east.atan2(to[1] - from[1]).to_degrees().rem_euclid(360.0);
    let wind = WINDS[(turn / 45.0).round() as usize % WINDS.len()];
    let metres = ground::distance(from, to).round();
    format!("B está a {} de A, hacia {wind}.", distance(metres))
}

/// Latitude first, as other maps write it and accept it.
pub fn coordinates([lon, lat]: Place) -> String {
    format!("{lat:.5}, {lon:.5}")
}

/// Publishers separate names with a dot in the middle and write days as codes. Here they read as
/// a list and as days.
pub fn plain(text: &str) -> String {
    let text = text.replace(" · ", ", ").replace("; ", ", ");
    let day = |word: &str| word.parse::<NaiveDate>().map_or_else(|_| word.to_owned(), time::date);
    text.split(' ').map(day).collect::<Vec<_>>().join(" ")
}

/// Ends a sentence, unless an abbreviation such as `D.C.` already did.
pub fn stop(text: &str) -> String {
    let end = if text.ends_with('.') { "" } else { "." };
    format!("{text}{end}")
}

pub fn total(found: &Selection, name: &str) -> Option<f64> {
    found.totals.iter().find(|total| total.name == name)?.value
}

pub fn distribution<'a>(found: &'a Selection, name: &str) -> Option<&'a Distribution> {
    found.distributions.iter().find(|distribution| distribution.name == name)
}

/// A value beside its name. What is counted is already in the name, so only measures say their
/// unit.
pub fn figure(value: f64, unit: Option<&str>) -> String {
    match unit {
        Some("COP/m²") => format!("{} por m²", pesos(value)),
        Some("personas/km²") => joined(&fmt::float(value, 0), "por km²"),
        Some("%") => percent(value),
        Some("km²") => joined(&fmt::float(value, 2), "km²"),
        Some("ha") => joined(&fmt::float(value, 1), "ha"),
        Some("m²") => joined(&fmt::float(value, 0), "m²"),
        _ => fmt::float(value, 1),
    }
}

pub fn pesos(value: f64) -> String {
    joined("$", &fmt::float(value, 0))
}

pub fn percent(value: f64) -> String {
    if value > 0.0 && value < 0.1 {
        format!("menos de {}", joined("0,1", "%"))
    } else {
        joined(&fmt::float(value, 1), "%")
    }
}

/// What lies between two percentages.
pub fn points(value: f64) -> String {
    let number = fmt::float(value, 1);
    let name = if number == "1" { "punto" } else { "puntos" };
    format!("{number} {name}")
}

/// What each feature of a layer is, one and many.
pub fn thing(layer: &Layer) -> (&'static str, &'static str) {
    match layer.reading {
        Reading::CensusBlocks => ("manzana", "manzanas"),
        Reading::PopulationZones => ("zona", "zonas"),
        Reading::Buildings => ("bloque de construcción", "bloques de construcción"),
        Reading::Events => ("siniestro vial", "siniestros viales"),
        Reading::Sites => ("equipamiento", "equipamientos"),
        Reading::Zones if layer.is_hazard() => ("área marcada", "áreas marcadas"),
        Reading::Zones => ("manzana", "manzanas"),
    }
}

pub fn capital(text: &str) -> String {
    let mut letters = text.chars();
    letters.next().map(|first| first.to_uppercase().chain(letters).collect()).unwrap_or_default()
}
