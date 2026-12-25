//! The drawing and what its script needs to know. The rules of each layer are decided here, so
//! the script only draws, moves the circle and asks for the next reading.

use serde_json::{Map, Value, json};
use traza_web::{Html, assets, html};
use url::form_urlencoded::Serializer;

use super::{
    cells,
    legend::Legend,
    pick::{self, Offers},
    reading::{self, LISTED},
    scene::Scene,
    view::{Tab, View, radii},
};
use crate::{
    ground::Place,
    layers::{Ask, Layer, Reading},
    service::Standing,
    store::Edition,
};

/// What the script imports, announced so that the browser asks for everything at once.
const IMPORTS: [&str; 8] = [
    "geo-circle.js",
    "geo-ground.js",
    "geo-map.js",
    "geo-parts.js",
    "geo-style.js",
    "geo-tip.js",
    "maplibre-gl.mjs",
    "maplibre-gl-shared.mjs",
];

fn tiles(edition: &Edition) -> String {
    format!("/v1/geo/layers/{}/tiles/{}/{{z}}/{{x}}/{{y}}", edition.layer.id, edition.revision())
}

/// The map with its tools and its legend.
pub fn stage(scene: &Scene, offers: &Offers) -> Html {
    let layer = scene.view.layer;
    let relief = relief(layer);
    let table = without(scene);
    let icon = |path: &str| {
        html! {
            svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor"
                stroke-width="2" aria-hidden="true" { path d=(path) {} }
        }
    };
    html! {
        @for file in IMPORTS { link rel="modulepreload" href=(assets::url(file)); }
        section.geo-stage aria-label="Mapa" {
            div.geo-map {
                div #mapa data-map=(settings(scene, offers)) {}
                p.geo-says role="status" {
                    span { "Cargando el mapa…" }
                    noscript { "Para dibujar el mapa hace falta JavaScript. " (table) }
                }
                div.geo-tools role="group" aria-label="Herramientas del mapa" hidden {
                    button.btn.small type="button" data-geo="draw" aria-pressed="false" { "Dibujar círculo" }
                    button.btn.small type="button" data-geo="center" { "Centrar" }
                    @if relief.is_some() {
                        button.btn.small type="button" data-geo="relief" aria-pressed="false" { "Ver relieve" }
                    }
                }
                div.geo-zoom role="group" aria-label="Escala del mapa" hidden {
                    button.btn type="button" data-geo="in" aria-label="Acercar" { (icon("M8 2v12M2 8h12")) }
                    button.btn type="button" data-geo="out" aria-label="Alejar" { (icon("M2 8h12")) }
                }
            }
            // On a phone the reading is far below, so the answer is also under the drawing.
            p.geo-said.big #geo-dicho role="status" { (reading::finding(scene)) }
            (key(scene, relief.map(|(_, _, note)| note)))
        }
    }
}

/// The way out for whoever cannot use the drawing.
fn without(scene: &Scene) -> Html {
    let table = scene.view.shown_as(Tab::Table).address();
    html! { a href=(table) data-place=(Tab::Table) { "Leer lo mismo sin el mapa" } }
}

/// The legend, below the drawing as in a printed sheet.
fn key(scene: &Scene, relief: Option<&str>) -> Html {
    let layer = scene.view.layer;
    html! {
        div.geo-key {
            div data-key="layer" { (Legend::of(layer).draw(gaps(scene))) }
            @if layer.points {
                div data-key="hexagons" hidden { p.strong {} ul.classes {} }
            }
            @if let Some(note) = relief { p.muted data-key="relief" hidden { (note) } }
            details {
                summary { "Cómo se usa el mapa" }
                p {
                    "Presiona donde quieras leer. Arrastra el centro del círculo para moverlo y "
                    "el punto de su borde para cambiar el radio."
                }
                p {
                    "Con el teclado, las flechas mueven el mapa, más y menos cambian la escala y "
                    "Entrar pone el círculo en el centro. Las flechas también mueven el círculo "
                    "cuando su centro está seleccionado."
                }
                p { (without(scene)) }
            }
        }
    }
}

/// Whether the source left something of what the map paints without a value.
fn gaps(scene: &Scene) -> bool {
    let quality = &scene.edition.manifest.quality;
    let field = scene.view.layer.map_field;
    let counts = [&quality.values_missing, &quality.values_out_of_range];
    counts.iter().any(|counts| counts.get(field).is_some_and(|count| *count > 0))
}

/// How each layer is drawn.
fn settings(scene: &Scene, offers: &Offers) -> Value {
    let layer = scene.view.layer;
    let legend = Legend::of(layer);
    let relief = relief(layer).map(|(base, height, _)| json!({ "base": base, "height": height }));
    let names = offers.ready(layer.city).any(|other| other.reading == Reading::PopulationZones);
    json!({
        "revision": scene.edition.revision(),
        "tiles": tiles(&scene.edition),
        "part": layer.tile_layer,
        "zooms": [layer.min_zoom(), layer.max_zoom()],
        "points": layer.points,
        "scales": cells::scales(),
        // Whole features count or not. The rest are measured up to the line of the circle.
        "whole": layer.id_limit > 0,
        "color": legend.paint(layer.map_field),
        "blank": legend.blank(layer.map_field).filter(|_| !layer.points),
        "rank": rank(layer),
        "relief": relief,
        "tip": tip(layer),
        "base": base(layer, offers),
        "names": names.then(|| format!("/geo/nombres/{}", layer.city.id)),
        "outlines": assets::url("outlines.json"),
        "drawn": scene.edition.manifest.features.bounds.unwrap_or(layer.city.bounds),
        "radii": radii(layer),
    })
}

/// Census blocks under other layers, so that a person can tell the streets.
fn base(layer: &Layer, offers: &Offers) -> Option<Value> {
    if matches!(layer.reading, Reading::CensusBlocks | Reading::PopulationZones) {
        return None;
    }
    let blocks = offers.of(layer.city).find(|o| o.layer.reading == Reading::CensusBlocks)?;
    let Standing::Ready(edition) = &blocks.standing else { return None };
    Some(json!({
        "tiles": tiles(edition),
        "part": blocks.layer.tile_layer,
        "zooms": [blocks.layer.min_zoom(), blocks.layer.max_zoom()],
        // Zones cover the ground, so the streets have to be drawn over them.
        "above": layer.is_hazard(),
    }))
}

/// Which points go on top, and how large they are.
fn rank(layer: &Layer) -> Option<Value> {
    let severity = |values: [f64; 3]| {
        let [damage, injury, death] = values;
        json!(["match", ["get", "severity"], "CON MUERTOS", death, "CON HERIDOS", injury, damage])
    };
    match layer.reading {
        Reading::Events => {
            Some(json!({ "order": severity([0.0, 1.0, 2.0]), "size": severity([0.75, 1.0, 1.5]) }))
        }
        Reading::Sites => Some(json!({ "order": 0, "size": 1.2 })),
        _ => None,
    }
}

/// Where each volume begins and how high it goes, and what that height means.
fn relief(layer: &Layer) -> Option<(Value, Value, &'static str)> {
    let number = |name: &str, usual: i64| json!(["to-number", ["get", name], usual]);
    match layer.reading {
        Reading::Buildings => {
            let start = json!(["max", number("level_offset", 0), 0]);
            Some((
                json!(["*", start, 3]),
                json!(["*", ["+", start, number("floors", 1)], 3]),
                "La altura es un esquema de 3 metros por piso. El catastro no publica alturas en \
                 metros.",
            ))
        }
        Reading::CensusBlocks => Some((
            json!(0),
            json!(["*", ["sqrt", number("persons", 0)], 9]),
            "La altura crece con las personas de cada manzana. No es la altura de los edificios.",
        )),
        Reading::Events => Some((
            json!(0),
            json!(["*", ["get", "share"], 1400]),
            "Desde lejos, la altura crece con los siniestros de cada hexágono.",
        )),
        Reading::Zones if layer.zone_value.is_some() => Some((
            json!(0),
            json!(["/", number(layer.map_field, 0), 25_000]),
            "La altura crece con el valor del suelo. No es la altura de los edificios.",
        )),
        _ => None,
    }
}

/// What appears next to the pointer, line by line.
fn tip(layer: &Layer) -> Vec<Value> {
    let names = |name: &str| -> Map<String, Value> {
        let categories = layer.field(name).map_or(&[][..], |field| field.categories);
        categories.iter().map(|(key, label)| ((*key).to_owned(), json!(label))).collect()
    };
    let named = |name: &str| json!({ "of": name, "names": names(name) });
    match layer.reading {
        Reading::CensusBlocks => vec![
            json!({ "of": "persons", "text": "{} personas", "one": "1 persona", "blank": "Sin dato publicado" }),
            json!({ "text": "En la manzana completa, censo de 2018" }),
        ],
        Reading::PopulationZones => vec![
            json!({ "of": "upz_name", "title": true }),
            json!({ "of": "persons", "text": "{} personas proyectadas para 2026" }),
        ],
        Reading::Buildings => vec![
            json!({ "of": "floors", "text": "{} pisos", "one": "1 piso", "blank": "Sin dato de pisos" }),
            json!({ "of": "level_offset", "text": "Arranca {} pisos arriba", "one": "Arranca un piso arriba", "above": 0 }),
            json!({ "of": "cantilever", "names": { "1": "Con voladizo" } }),
            json!({ "of": "improvement", "names": { "1": "Mejora sobre predio ajeno" } }),
        ],
        Reading::Events => vec![
            named("severity"),
            named("crash_class"),
            json!({ "of": "year", "text": "En {}", "plain": true }),
            json!({ "of": "hour", "text": "Entre las {}:00 y las {}:59" }),
        ],
        Reading::Sites => vec![json!({ "of": "group", "title": true })],
        Reading::Zones if layer.zone_value.is_some() => vec![json!({
            "of": layer.map_field, "text": "$ {} por m²", "blank": "Sin dato publicado",
        })],
        Reading::Zones => vec![json!({
            "of": layer.map_field, "names": names(layer.map_field), "blank": "Sin dato publicado",
        })],
    }
}

/// What changes with every reading: the circle, the part of the layer that is kept and every
/// address that depends on them.
pub fn state(scene: &Scene, offers: &Offers) -> Value {
    let view = &scene.view;
    let layer = view.layer;
    let links: Map<String, Value> = pick::addresses(view, offers)
        .into_iter()
        .map(|(name, address)| (name, address.into()))
        .collect();
    let spots = scene.near.iter().take(LISTED);
    json!({
        "revision": scene.edition.revision(),
        "place": view.place,
        "radius": view.radius_m,
        "whole": view.whole,
        "from": view.from,
        "query": view.query(),
        "links": links,
        "keep": keep(view),
        "ids": counted(scene),
        "hexagons": layer.points.then(|| cells::address(view, scene.edition.revision())),
        "spots": spots.map(|(named, _)| json!([named.name, named.place])).collect::<Vec<_>>(),
        "said": reading::finding(scene),
    })
}

/// The filters of the view as a rule of the drawing.
fn keep(view: &View) -> Option<Value> {
    let mut rules = vec![json!("all")];
    for filter in view.layer.filters() {
        let Some(values) = view.filters.get(filter.name) else { continue };
        let value = json!(["get", filter.name]);
        rules.push(json!(["has", filter.name]));
        rules.push(match filter.ask {
            Ask::Range(least, most) => {
                let (low, high) = view.span(&filter, (least, most));
                json!(["all", [">=", value, low], ["<=", value, high]])
            }
            Ask::Set(_) => json!(["in", value, ["literal", values]]),
        });
    }
    (rules.len() > 1).then_some(Value::Array(rules))
}

/// Where the script learns which features were counted. One address for each place.
fn counted(scene: &Scene) -> Vec<String> {
    let view = &scene.view;
    let layer = view.layer;
    if layer.id_limit == 0 || layer.points || view.whole {
        return Vec::new();
    }
    let address = |[lon, lat]: Place| {
        let mut query = Serializer::new(String::new());
        query.append_pair("revision", scene.edition.revision());
        query.append_pair("lon", &lon.to_string());
        query.append_pair("lat", &lat.to_string());
        query.append_pair("radius_m", &view.radius_m.to_string());
        for (name, values) in &view.filters {
            query.append_pair(name, &values.join(","));
        }
        format!("/v1/geo/layers/{}/selection?{}", layer.id, query.finish())
    };
    let first = view.first().map(|circle| circle.center());
    first.into_iter().chain([view.place]).map(address).collect()
}
