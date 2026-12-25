//! One map or map service: what it shows, where, at which scale and how someone gets to it.

use traza_kit::{fmt, text::fold, time};
use traza_web::{
    Html, html,
    ui::{self, Page, Section, Tone},
};

use super::{certainty, layers_origin, list::item, lower, outside, told};
use crate::{
    atlas::{At, Atlas, Entry},
    layer::{By, Layer, Reading, Way},
};

/// Other layers of the same class shown at the end.
const KIN: usize = 6;

pub fn page(atlas: &Atlas, entry: &Entry, at: usize) -> Page {
    let (layer, map) = (&atlas.layers[at], &atlas.maps[at]);
    let mut page = Page::new(entry.title.clone(), Section::Atlas)
        .crumb("/sources", "Atlas de fuentes")
        .lead(lead(layer, map))
        .style("atlas.css")
        .body(html! {
            div.split {
                div.stack.sections {
                    @if map.background {
                        (ui::note(Tone::Info, "Es un fondo para otros mapas",
                            html! { p { "Sirve para dibujar debajo de otros datos. No trae información para analizar." } }))
                    }
                    @if !layer.about.trim().is_empty() {
                        section { h2 { "Lo que dice quien la publica" } (told(&layer.about)) }
                    }
                    (ways(map))
                    (kin(atlas, entry))
                }
                aside.stack { (facts(atlas, layer, map, entry)) }
            }
        })
        .origin(layers_origin());
    if let Some(record) = map.record {
        page = page
            .crumb(format!("/sources?tema={}", record.topic.id), record.topic.label)
            .crumb(format!("/sources/clase/{}", record.id), record.label);
    }
    page
}

fn lead(layer: &Layer, map: &Reading) -> Html {
    let class = map.record.map(|record| record.label);
    let place = map.place.map(|place| place.full());
    html! {
        (layer.kind.label())
        @if let Some(class) = class { " sobre " (lower(class)) }
        @if let Some(place) = place { " en " (place) }
        "."
        @if let Some(scale) = map.scale { " Escala 1:" (fmt::int(scale)) "." }
        @if let Some(year) = map.year { " Es de " (year) "." }
    }
}

fn ways(map: &Reading) -> Html {
    let does = |way: &Way| match way.by {
        By::Wfs => "Entrega los elementos con sus atributos.",
        By::ArcGis => "Un programa puede pedirle los elementos o la imagen.",
        By::File => "Se descarga completa.",
        By::Wms | By::Wmts => "Solo dibuja el mapa. No entrega los valores.",
        By::Page => "Describe la capa o lleva a su visor.",
    };
    html! {
        section {
            h2 { "Cómo llegar a los datos" }
            @if map.ways.is_empty() {
                p { "El catálogo describe esta capa y no publica una dirección para obtenerla. Hay que pedirla a la entidad." }
            } @else {
                ul.ways {
                    @for way in &map.ways {
                        li {
                            div {
                                b { (way.by.label()) }
                                p { (does(way)) }
                                @if !way.public {
                                    p.muted { "Su dirección solo funciona dentro de la entidad." }
                                }
                                code { (host(&way.href)) }
                            }
                            div.row {
                                @if way.public { (outside(&way.href, "Abrir", "btn small")) }
                                (ui::copy(&way.href, "Copiar dirección"))
                            }
                        }
                    }
                }
            }
        }
    }
}

fn host(href: &str) -> String {
    let url = url::Url::parse(href).ok();
    url.as_ref().and_then(|url| url.host_str()).unwrap_or(href).to_owned()
}

/// Other sources about the same: first those of the same place.
pub fn kin(atlas: &Atlas, entry: &Entry) -> Html {
    let Some(record) = entry.record else { return html! {} };
    let place = entry.place.map(|place| place.code);
    let mut others: Vec<&Entry> = atlas
        .entries
        .iter()
        .filter(|other| other.id != entry.id)
        .filter(|other| other.record.is_some_and(|other| other.id == record.id))
        .collect();
    let total = others.len();
    if total == 0 {
        return html! {};
    }
    others.sort_by(|a, b| {
        let rank = |other: &Entry| {
            let same = place.is_some() && other.place.map(|place| place.code) == place;
            (same, matches!(other.at, At::Table(_)), other.use_of())
        };
        rank(b).partial_cmp(&rank(a)).unwrap_or(std::cmp::Ordering::Equal)
    });
    html! {
        section {
            div.row.between {
                h2 { "Más sobre lo mismo" }
                a href=(format!("/sources?clase={}", record.id)) {
                    "Ver las " (fmt::int(total as i64 + 1)) " fuentes de esta clase"
                }
            }
            (ui::items(others.into_iter().take(KIN).map(|other| item(atlas, other))))
        }
    }
}

fn facts(atlas: &Atlas, layer: &Layer, map: &Reading, entry: &Entry) -> Html {
    let day = |text: &str| text.get(..10).and_then(|day| day.parse().ok()).map(time::date);
    let mut rows: Vec<(&'static str, Html)> = Vec::new();
    if !entry.publisher.is_empty() {
        let query = url::form_urlencoded::Serializer::new(String::new())
            .append_pair("entidad", &entry.publisher)
            .finish();
        rows.push(("Publica", html! { a href={ "/sources?" (query) } { (entry.publisher) } }));
    }
    if let Some(place) = map.place {
        rows.push(("Lugar", html! { a href=(place.href()) { (place.full()) } }));
    }
    let formats: std::collections::BTreeSet<&str> =
        layer.format.iter().map(|f| format(f)).collect();
    if !formats.is_empty() {
        rows.push(("Formato", html! { (formats.into_iter().collect::<Vec<_>>().join(", ")) }));
    }
    if let Some(shape) = layer.shape.as_deref().and_then(shape) {
        rows.push(("Contenido", html! { (shape) }));
    }
    if let Some(crs) = layer.crs.iter().find_map(|crs| coordinates(crs)) {
        rows.push(("Coordenadas", html! { (crs) }));
    }
    if let Some(every) = layer.frequency.as_deref().and_then(frequency) {
        rows.push(("Frecuencia declarada", html! { (every) }));
    }
    let dates = [
        ("Creada", layer.created.as_deref()),
        ("Publicada", layer.published.as_deref()),
        ("Ficha revisada", layer.meta_at.as_deref()),
    ];
    for (name, date) in dates {
        if let Some(date) = date.and_then(day) {
            rows.push((name, html! { (date) }));
        }
    }
    rows.push((
        "Licencia",
        html! {
            (entry.terms.label())
            small { (entry.terms.in_a_paid_product()) }
        },
    ));
    rows.push(("Clase asignada", certainty(map.sure)));
    if entry.title != layer.name && !layer.name.is_empty() {
        rows.push(("Nombre en su origen", html! { (layer.name) }));
    }
    let limits: Vec<&str> = layer.limits(&atlas.limits).collect();
    html! {
        h2 { "Ficha" }
        (ui::facts_lines(rows))
        @if !limits.is_empty() {
            (ui::more("Lo que su titular escribió sobre el uso", html! {
                div.stack.tight.told { @for limit in limits { p { (limit) } } }
            }))
        }
    }
}

/// Offices write the same format in a hundred ways.
fn format(text: &str) -> &str {
    let folded = fold(text);
    let has = |word: &str| folded.contains(word);
    if has("geopackage") || has("gpkg") {
        "GeoPackage"
    } else if has("geodatabase") || has("gdb") {
        "Geodatabase"
    } else if has("shape") || has(".shp") {
        "Shapefile"
    } else if has("tif") {
        "TIFF"
    } else if has("pdf") || has("portable document") {
        "PDF"
    } else if has("servicio web") || has("web gis") || has("wms") {
        "Servicio web"
    } else if has("raster") {
        "Ráster"
    } else if has("digital") {
        "Archivo digital"
    } else {
        text.trim()
    }
}

fn shape(code: &str) -> Option<&'static str> {
    Some(match code {
        "vector" => "Puntos, líneas o polígonos",
        "grid" => "Imagen o cuadrícula",
        "textTable" => "Tabla",
        "video" => "Video",
        _ => return None,
    })
}

/// The reference system by its code, which offices hide inside long descriptions.
fn coordinates(text: &str) -> Option<&'static str> {
    const KNOWN: [(&str, &str); 8] = [
        ("9377", "Origen Nacional (EPSG 9377)"),
        ("3114", "MAGNA-SIRGAS, oeste lejano (EPSG 3114)"),
        ("3115", "MAGNA-SIRGAS, oeste (EPSG 3115)"),
        ("3116", "MAGNA-SIRGAS, Bogotá (EPSG 3116)"),
        ("3117", "MAGNA-SIRGAS, este central (EPSG 3117)"),
        ("4686", "MAGNA-SIRGAS en grados (EPSG 4686)"),
        ("4326", "WGS 84 en grados (EPSG 4326)"),
        ("4336", "ITRF94 geocéntrico (EPSG 4336)"),
    ];
    let named = KNOWN.iter().find(|(code, _)| text.contains(code)).map(|(_, name)| *name);
    named.or_else(|| {
        let folded = fold(text);
        if folded.contains("origen nacional") {
            Some(KNOWN[0].1)
        } else if folded.contains("bogota zone") {
            Some(KNOWN[3].1)
        } else {
            None
        }
    })
}

fn frequency(code: &str) -> Option<&'static str> {
    Some(match code {
        "continual" => "Todo el tiempo",
        "daily" => "Cada día",
        "fortnightly" => "Cada quince días",
        "monthly" => "Cada mes",
        "quarterly" => "Cada tres meses",
        "biannually" => "Cada seis meses",
        "annually" => "Cada año",
        "asNeeded" => "Cuando hace falta",
        "irregular" | "periodic" => "Sin fecha fija",
        "notPlanned" => "No se vuelve a actualizar",
        _ => return None,
    })
}
