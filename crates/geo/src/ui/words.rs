//! What the figures say, in sentences a person would use.

use chrono::NaiveDate;
use traza_kit::{fmt, time};

use crate::{
    ground::{self, Place, disc},
    layers::{Layer, Reading, Theme},
    names::readable,
    selection::{Distribution, Selection, Share},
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

fn pesos(value: f64) -> String {
    joined("$", &fmt::float(value, 0))
}

pub fn percent(value: f64) -> String {
    if value > 0.0 && value < 0.1 {
        format!("menos de {}", joined("0,1", "%"))
    } else {
        joined(&fmt::float(value, 1), "%")
    }
}

fn whole(value: Option<f64>) -> i64 {
    value.unwrap_or_default().round() as i64
}

/// The part with most of something, if any part has some.
fn largest(distribution: Option<&Distribution>) -> Option<(&Share, f64)> {
    let items = &distribution?.items;
    let sum: f64 = items.iter().map(|item| item.value).sum();
    let first = items.iter().filter(|item| item.value > 0.0);
    first.max_by(|a, b| a.value.total_cmp(&b.value)).map(|item| (item, 100.0 * item.value / sum))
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

/// Where the reading was made, to continue a sentence.
fn scope(found: &Selection) -> String {
    found.circle.map_or_else(
        || "en toda la capa".into(),
        |circle| format!("en este círculo de {}", distance(circle.radius_m)),
    )
}

pub fn capital(text: &str) -> String {
    let mut letters = text.chars();
    letters.next().map(|first| first.to_uppercase().chain(letters).collect()).unwrap_or_default()
}

/// To continue a sentence with something that begins one.
fn small(text: &str) -> String {
    let mut letters = text.chars();
    letters.next().map(|first| first.to_lowercase().chain(letters).collect()).unwrap_or_default()
}

/// Years the reading keeps, such as `entre 2022 y 2026`.
fn years(found: &Selection) -> String {
    match found.filters.get("year").map(Vec::as_slice) {
        Some([from, to]) if from == to => format!("en {from}"),
        Some([from, to]) => format!("entre {from} y {to}"),
        _ => "desde 2015".into(),
    }
}

/// The hazard as its name says it: `inundación`, `movimientos en masa`.
fn threat(layer: &Layer) -> &str {
    layer.name.strip_prefix("Amenaza por ").unwrap_or(&layer.name)
}

/// The finding in one or two sentences.
pub fn finding(layer: &Layer, found: &Selection) -> String {
    told(layer, found, &scope(found))
}

fn told(layer: &Layer, found: &Selection, scope: &str) -> String {
    match layer.reading {
        Reading::CensusBlocks => match total(found, "persons") {
            None if found.count == 0 => format!("No hay manzanas del censo {scope}."),
            None => format!("El DANE no publicó la población de las manzanas que hay {scope}."),
            persons => format!(
                "{} vivían {} en 2018, en {} y {}.",
                capital(scope),
                fmt::count(whole(persons), "persona", "personas"),
                fmt::count(whole(total(found, "households")), "hogar", "hogares"),
                fmt::count(found.count, "manzana", "manzanas"),
            ),
        },
        Reading::PopulationZones => zones_of_people(found, scope),
        Reading::Buildings => {
            let Some(median) = total(found, "median_floors") else {
                return format!("No hay construcciones del catastro {scope}.");
            };
            format!(
                "{} hay {}. La mitad tiene {} o menos.",
                capital(scope),
                fmt::count(found.count, "bloque de construcción", "bloques de construcción"),
                fmt::count(median.floor() as i64, "piso", "pisos"),
            )
        }
        Reading::Events => crashes(found, scope),
        Reading::Zones => ground(layer, found, scope),
        Reading::Sites => {
            let kinds = largest(distribution(found, "group"));
            let Some((kind, _)) = kinds else {
                return format!("No hay equipamientos {scope}.");
            };
            let many = fmt::count(found.count, "equipamiento", "equipamientos");
            format!(
                "{} hay {many}. El grupo más numeroso es {}, con {}.",
                capital(scope),
                readable(&kind.label).to_lowercase(),
                fmt::float(kind.value, 0),
            )
        }
    }
}

fn zones_of_people(found: &Selection, scope: &str) -> String {
    let people = fmt::count(whole(total(found, "persons")), "persona", "personas");
    match (found.circle, found.count) {
        (Some(_), 0) => {
            format!("Ninguna zona tiene su centro {scope}. Amplía el radio o lee toda la capa.")
        }
        (Some(_), 1) => format!(
            "Una zona tiene su centro en este círculo. Completa suma {people} proyectadas para \
             2026."
        ),
        (Some(_), count) => format!(
            "{count} zonas tienen su centro en este círculo. Completas suman {people} \
             proyectadas para 2026."
        ),
        (None, count) => {
            format!("Las {count} zonas de la ciudad suman {people} proyectadas para 2026.")
        }
    }
}

fn crashes(found: &Selection, scope: &str) -> String {
    let when = capital(&years(found));
    if found.count == 0 {
        return format!("{when} no se registraron siniestros viales {scope}.");
    }
    let part = |name: &str| whole(total(found, name));
    let (all, dead, hurt) = (found.count as i64, part("fatal"), part("injury"));
    let detail = match (dead, hurt) {
        (0, 0) if all == 1 => "No dejó muertos ni heridos.".into(),
        (0, 0) => "Ninguno dejó muertos ni heridos.".into(),
        (1, 0) if all == 1 => "Dejó muertos.".into(),
        (0, 1) if all == 1 => "Dejó heridos.".into(),
        (dead, 0) if dead == all => "En todos hubo muertos.".into(),
        (0, hurt) if hurt == all => "En todos hubo heridos y en ninguno muertos.".into(),
        (dead, 0) => format!("Hubo muertos en {}.", fmt::int(dead)),
        (0, hurt) => format!("Hubo heridos en {} y muertos en ninguno.", fmt::int(hurt)),
        _ => format!("Hubo muertos en {} y heridos en {}.", fmt::int(dead), fmt::int(hurt)),
    };
    let many = fmt::count(found.count, "siniestro vial", "siniestros viales");
    let verb = if found.count == 1 { "se registró" } else { "se registraron" };
    format!("{when} {verb} {many} {scope}. {detail}")
}

/// What covers the ground, by the subject of the layer.
fn ground(layer: &Layer, found: &Selection, scope: &str) -> String {
    if layer.theme == Theme::Hazard {
        return hazard(layer, found, scope);
    }
    if layer.zone_value.is_some() {
        return match total(found, "value_mean") {
            Some(value) => format!(
                "El metro cuadrado de suelo vale en promedio {} {scope}, según la referencia del \
                 catastro para 2026.",
                pesos(value)
            ),
            None => format!("El catastro no publicó un valor del suelo {scope}."),
        };
    }
    let Some((first, share)) = largest(distribution(found, "area_by_category")) else {
        return format!("No hay manzanas de esta capa {scope}.");
    };
    let (name, part) = (first.label.to_lowercase(), percent(share));
    match layer.zone_category {
        Some("stratum") if name.starts_with("estrato") => format!(
            "El {name} es el que más terreno ocupa {scope}, con el {part} del área de manzanas."
        ),
        Some("stratum") => format!(
            "La mayor parte del terreno {scope} aparece {name}, el {part} del área de manzanas."
        ),
        _ => format!(
            "El uso que más terreno ocupa {scope} es {name}, con el {part} del área de manzanas."
        ),
    }
}

/// Levels of a hazard with how much ground each one covers, from the most to the least severe.
fn levels(found: &Selection) -> Vec<(&'static str, f64)> {
    let areas = distribution(found, "area_by_category").map(|areas| areas.items.as_slice());
    let area = |label: &str| {
        let item = areas.unwrap_or_default().iter().find(|item| item.label == label)?;
        (item.value > 0.0).then_some(item.value)
    };
    [("Amenaza alta", "alta"), ("Amenaza media", "media"), ("Amenaza baja", "baja")]
        .into_iter()
        .filter_map(|(label, name)| Some((name, area(label)?)))
        .collect()
}

fn hazard(layer: &Layer, found: &Selection, scope: &str) -> String {
    let threat = threat(layer);
    let levels = levels(found);
    let Some(((worst, area), others)) = levels.split_first() else {
        return if found.count == 0 {
            format!(
                "El plan de ordenamiento de 2021 no marca amenaza por {threat} {scope}. Eso no \
                 quiere decir que no pueda ocurrir."
            )
        } else {
            format!(
                "El plan de ordenamiento de 2021 no definió el nivel de amenaza por {threat} \
                 {scope}."
            )
        };
    };
    let size = |area: f64| match found.circle {
        Some(circle) => format!("el {}", percent(share_of(circle.radius_m, area))),
        None => figure(area, Some("ha")),
    };
    let others: Vec<String> =
        others.iter().map(|(name, area)| format!("{} {name}", size(*area))).collect();
    let others = match &others[..] {
        [] => String::new(),
        [one] => format!(" y {one}"),
        [first, last, ..] => format!(", {first} y {last}"),
    };
    match found.circle {
        Some(circle) => format!(
            "{} de este círculo de {} tiene amenaza {worst} por {threat}{others}.",
            capital(&size(*area)),
            distance(circle.radius_m),
        ),
        None => format!("Hay {} con amenaza {worst} por {threat}{others}.", size(*area)),
    }
}

/// Part of a circle, from 0 to 100, that some hectares cover.
fn share_of(radius_m: f64, hectares: f64) -> f64 {
    100.0 * hectares * 10_000.0 / disc(radius_m)
}

/// The finding in a few words, to compare layers at a glance.
pub fn gist(layer: &Layer, found: &Selection) -> String {
    if found.count == 0 {
        return match layer.reading {
            Reading::Zones if layer.is_hazard() => "Sin zonas marcadas en el plan de 2021".into(),
            Reading::Events => format!("Ninguno registrado {}", years(found)),
            Reading::PopulationZones => "Ninguna zona tiene aquí su centro".into(),
            Reading::Buildings => "Ninguna construcción en este círculo".into(),
            Reading::Sites => "Ningún sitio en este círculo".into(),
            Reading::CensusBlocks | Reading::Zones => "Ninguna manzana en este círculo".into(),
        };
    }
    let unknown = || "Sin dato publicado".to_owned();
    match layer.reading {
        Reading::CensusBlocks => total(found, "persons")
            .map_or_else(unknown, |people| fmt::count(whole(Some(people)), "persona", "personas")),
        Reading::PopulationZones => {
            let people = whole(total(found, "persons"));
            let zones = fmt::count(found.count, "zona completa", "zonas completas");
            format!("{} en {zones}", fmt::count(people, "persona", "personas"))
        }
        Reading::Buildings => fmt::count(found.count, "bloque", "bloques"),
        Reading::Events => {
            let dead = match whole(total(found, "fatal")) {
                0 => "ninguno".into(),
                dead => fmt::int(dead),
            };
            format!("{} {}, {dead} con muertos", fmt::int(found.count), years(found))
        }
        Reading::Sites => fmt::count(found.count, "sitio", "sitios"),
        Reading::Zones if layer.zone_value.is_some() => {
            total(found, "value_mean").map_or_else(unknown, |value| figure(value, Some("COP/m²")))
        }
        Reading::Zones if layer.is_hazard() => match (levels(found).first(), found.circle) {
            (Some((name, area)), Some(circle)) => {
                format!("{} con amenaza {name}", percent(share_of(circle.radius_m, *area)))
            }
            (Some((name, area)), None) => {
                format!("{} con amenaza {name}", figure(*area, Some("ha")))
            }
            (None, _) => "Nivel sin definir".into(),
        },
        Reading::Zones => {
            let first = largest(distribution(found, "area_by_category"));
            first.map_or_else(unknown, |(first, share)| {
                format!("{} en el {}", first.label, percent(share))
            })
        }
    }
}

/// What changes from the first place of a comparison to the second one.
pub fn contrast(layer: &Layer, first: &Selection, second: &Selection) -> String {
    if first.count + second.count == 0 {
        return told(layer, second, "en ninguno de los dos círculos");
    }
    let main = |found: &Selection| match layer.reading {
        _ if found.count == 0 => None,
        Reading::CensusBlocks | Reading::PopulationZones => total(found, "persons"),
        Reading::Zones => total(found, "value_mean"),
        Reading::Buildings | Reading::Events | Reading::Sites => Some(found.count as f64),
    };
    let Some((before, after)) = main(first).zip(main(second)) else {
        let says = |found| small(&gist(layer, found));
        return format!("En A, {}. En B, {}.", says(first), says(second));
    };
    let many = |one: &str, many: &str| fmt::count(whole(Some(after)), one, many);
    let there = match layer.reading {
        Reading::CensusBlocks => format!("vivían {} en 2018", many("persona", "personas")),
        Reading::PopulationZones => {
            format!("se proyectan {} para 2026", many("persona", "personas"))
        }
        Reading::Buildings => {
            format!("hay {}", many("bloque de construcción", "bloques de construcción"))
        }
        Reading::Events => {
            format!("hubo {} {}", many("siniestro vial", "siniestros viales"), years(second))
        }
        Reading::Sites => format!("hay {}", many("equipamiento", "equipamientos")),
        Reading::Zones => {
            format!("el metro cuadrado de suelo vale en promedio {}", pesos(after))
        }
    };
    let gap = (after - before).abs();
    if gap < 0.5 {
        return format!("En B {there}, igual que en A.");
    }
    let size = if layer.zone_value.is_some() { pesos(gap) } else { fmt::float(gap, 0) };
    let way = if after > before { "más" } else { "menos" };
    format!("En B {there}, {size} {way} que en A.")
}
