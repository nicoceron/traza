//! The list of layers: what each one says, from when it is, whether it can be read here and how
//! every attempt to load it ended.

use std::sync::Arc;

use traza_kit::{Result, fmt, time};
use traza_web::{
    Caller, Html, Page, html,
    ui::{self, Item, Mark, Section, Tone, cell},
};

use super::{
    pending,
    pick::{self, Offers},
    sources,
    view::{Asked, Tab, View},
    words,
};
use crate::{
    acquire::{
        self,
        journal::{Attempt, Reference, SHOWN},
    },
    layers::{self, CITIES, City, Field, LAYERS, Layer, Meaning},
    manifest::Quality,
    service::{Geo, Standing},
    store::Edition,
};

const HERE: &str = "/geo?tab=review";

pub fn page(caller: &Caller, asked: &Asked, offers: &Offers) -> Result<Page> {
    if let Some(layer) = asked.one("layer").and_then(layers::find) {
        return detail(caller, layer, offers);
    }
    let only = asked.one("city").and_then(|id| CITIES.iter().find(|city| city.id == id));
    let city = only.or_else(|| offers.cities().next()).unwrap_or(&CITIES[0]);
    let shown = CITIES.iter().filter(|city| only.is_none_or(|only| only.id == city.id));
    Ok(Page::new("Capas del mapa", Section::Map)
        .lead("Qué dice cada capa, de cuándo es y si ya se puede leer aquí.")
        .style("geo.css")
        .body(html! {
            (pick::tabs(city, None, Tab::Layers))
            (cities(only))
            @for city in shown { (of_city(city, offers)) }
            (pending::draw())
            p {
                "El " a href="/sources" { "atlas de fuentes" }
                " tiene las demás fuentes públicas que Traza conoce, con o sin mapa."
            }
        }))
}

fn cities(only: Option<&City>) -> Html {
    let here = |id: Option<&str>| (only.map(|city| city.id) == id).then_some("true");
    html! {
        ul.chips aria-label="Ciudad" {
            li { a.chip href=(HERE) aria-current=[here(None)] { "Todas" } }
            @for city in &CITIES {
                li {
                    a.chip href={ (HERE) "&city=" (city.id) } aria-current=[here(Some(city.id))] {
                        (city.name)
                    }
                }
            }
        }
    }
}

fn of_city(city: &'static City, offers: &Offers) -> Html {
    let layers = LAYERS.iter().filter(|layer| layer.city.id == city.id);
    html! {
        section {
            h2 { (city.name) }
            (ui::items(layers.map(|layer| {
                let standing = offers.standing(layer);
                let item = Item::new(format!("{HERE}&layer={}", layer.id), &layer.name)
                    .body(&layer.about)
                    .aside(state(standing));
                match standing {
                    Some(Standing::Ready(edition)) => item
                        .meta(words::plain(&edition.manifest.source.content_period))
                        .meta(records(layer, edition))
                        .meta(html! { "Leída el " (time::moment(edition.manifest.acquisition.retrieved_to)) }),
                    Some(Standing::Down(why)) => {
                        item.meta(&why.message).meta(words::plain(layer.source.content_period))
                    }
                    _ => item.meta(words::plain(layer.source.content_period)),
                }
            })))
        }
    }
}

/// How many things the layer has, by their name.
fn records(layer: &Layer, edition: &Edition) -> String {
    let count = edition.manifest.features.row_count as i64;
    let (one, many) = words::thing(layer);
    fmt::count(count, one, many)
}

fn state(standing: Option<&Standing>) -> Html {
    match standing {
        Some(Standing::Ready(edition)) if edition.manifest.is_sample() => {
            ui::mark(Mark::Half, "Datos de muestra")
        }
        Some(Standing::Ready(_)) => ui::mark(Mark::Full, "Lista para leer"),
        Some(Standing::Down(why)) => {
            ui::mark(if why.closed { Mark::Stop } else { Mark::Due }, pick::called(why)[0])
        }
        Some(Standing::Absent) | None => ui::mark(Mark::Open, "Sin cargar"),
    }
}

fn detail(caller: &Caller, layer: &'static Layer, offers: &Offers) -> Result<Page> {
    let standing = offers.standing(layer);
    let attempts = caller.read(|tx| acquire::attempts(tx, layer))?;
    let shelved = caller.get::<Geo>().shelved(caller)?;
    // A layer that operators closed shows what it is, never what it holds.
    let closed = matches!(standing, Some(Standing::Down(why)) if why.closed);
    let mut editions: Vec<_> = shelved.editions.iter().filter(|e| e.layer.id == layer.id).collect();
    editions.retain(|_| !closed);
    editions.sort_by(|a, b| b.revision().cmp(a.revision()));
    let ready = match standing {
        Some(Standing::Ready(edition)) => Some(&edition.manifest),
        _ => None,
    };
    let mut page = Page::new(layer.name.as_str(), Section::Map)
        .crumb(HERE, "Capas del mapa")
        .crumb(format!("{HERE}&city={}", layer.city.id), layer.city.name)
        .lead(layer.about.as_str())
        .style("geo.css");
    if let Some(manifest) = ready {
        let view = View::open(layer);
        page = page.origin(sources::origin(manifest)).actions(html! {
            (ui::main_btn(&view.address(), "Abrir en el mapa"))
            (ui::btn(&view.shown_as(Tab::Table).address(), "Leer sin el mapa"))
        });
    }
    Ok(page.body(html! {
        p { (state(standing)) }
        @if let Some(manifest) = ready {
            section { h2 { "Cómo se leyó y de dónde sale" } (sources::facts(manifest, None)) }
        } @else {
            (why_not(standing))
            section { h2 { "De dónde sale" } (definition(layer)) }
        }
        section {
            h2 { "Qué trae cada registro" }
            (columns(layer, ready.map(|manifest| &manifest.quality)))
        }
        @if !editions.is_empty() {
            section { h2 { "Ediciones guardadas" } (kept(layer, &editions)) }
        }
        section { h2 { "Intentos de carga" } (history(&attempts)) }
    }))
}

fn why_not(standing: Option<&Standing>) -> Html {
    match standing {
        Some(Standing::Down(why)) => pick::down(why, None),
        _ => ui::note(
            Tone::Info,
            "Esta capa no está cargada",
            "Traza sabe leerla, pero esta instalación todavía no la tiene. Para cargarla hay que \
             descargarla completa de su fuente, y las descargas completas están apagadas.",
        ),
    }
}

/// What is known of a layer before reading it.
fn definition(layer: &Layer) -> Html {
    let source = &layer.source;
    ui::facts_lines([
        (
            "Fuente",
            html! {
                a href=(source.landing_page) target="_blank" rel="noopener noreferrer" {
                    (words::plain(&source.title))
                }
                ", " (words::plain(source.publisher))
            },
        ),
        ("Periodo", html! { (words::plain(source.content_period)) }),
        (
            "Condiciones de uso",
            match source.terms_url {
                Some(terms) => html! {
                    a href=(terms) target="_blank" rel="noopener noreferrer" { "Las que publica la fuente" }
                },
                None => html! { "La fuente no dice bajo qué condiciones se puede reutilizar." },
            },
        ),
        ("Cómo se lee", html! { ul { @for note in &layer.notes { li { (note.1) } } } }),
    ])
}

fn columns(layer: &Layer, quality: Option<&Quality>) -> Html {
    let holds = |field: &Field| match (field.meaning, field.unit) {
        (Meaning::Count, Some("hogares")) => "Cuántos hogares hay".into(),
        (Meaning::Count, Some(unit)) => format!("Cuántas {unit} hay"),
        (Meaning::Hour, _) => Meaning::Hour.label().to_owned(),
        (_, Some(unit)) => format!("{}, en {unit}", field.meaning.label()),
        (meaning, None) => meaning.label().to_owned(),
    };
    let empty = |field: &Field| {
        let quality = quality?;
        let gaps = sources::gaps(quality, &field.name);
        Some(if gaps == [0, 0] { "Ninguno".into() } else { sources::missing(gaps) })
    };
    let mut names = vec!["Dato", "Qué contiene", "Nombre en la fuente", "Se ve en el mapa"];
    names.extend(quality.map(|_| "Valores que faltan"));
    let row = |field: &Field| {
        let name = html! {
            (field.label)
            @if !field.categories.is_empty() { small { (categories(field)) } }
        };
        let mut row = vec![
            cell(name),
            cell(holds(field)),
            cell(html! { code { (field.source) } }),
            cell(if field.drawn { "Sí" } else { "No" }),
        ];
        row.extend(empty(field).map(cell));
        row
    };
    html! {
        (ui::table(names).label("Qué trae cada registro").rows(layer.fields.iter().map(row)))
        p.muted {
            "Lo que no se ve en el mapa tampoco viaja con el dibujo. Traza solo lo usa para calcular "
            "las cifras de un círculo o de toda la capa."
        }
    }
}

fn categories(field: &Field) -> String {
    let mut names: Vec<&str> = Vec::new();
    for (_, label) in field.categories {
        if !names.contains(label) {
            names.push(label);
        }
    }
    names.join(", ")
}

fn kept(layer: &Layer, editions: &[&Arc<Edition>]) -> Html {
    html! {
        (ui::table(["Edición", "Leída de la fuente", "Contenido", "Uso"]).label("Ediciones guardadas").rows(
            editions.iter().map(|edition| vec![
                cell(html! { code { (edition.revision()) } }),
                cell(time::moment(edition.manifest.acquisition.retrieved_to)),
                cell(records(layer, edition)),
                cell(if edition.current { "La que se lee ahora" } else { "Guardada para lecturas anteriores" }),
            ])
        ))
    }
}

fn history(attempts: &[Attempt]) -> Html {
    let entry = |attempt: &Attempt| {
        let title = html! { strong { (attempt.phase.label()) } };
        (attempt.started_at, title, Some(outcome(attempt)))
    };
    html! {
        p {
            "Que un intento termine bien no aprueba la fuente, sus condiciones de uso ni su vigencia. "
            "Eso lo revisa una persona."
        }
        @if attempts.is_empty() {
            p {
                "No hay intentos registrados. Las ediciones anteriores a este historial no prueban "
                "que no hubiera fallos."
            }
        } @else {
            @if attempts.len() == SHOWN { p { "Estos son los " (SHOWN) " más recientes." } }
            (ui::history(&attempts.iter().map(entry).collect::<Vec<_>>()))
        }
    }
}

/// How an attempt ended, and what the source looked like when it no longer fitted.
fn outcome(attempt: &Attempt) -> Html {
    let edition = |edition: &Option<Reference>, none: &str| match edition {
        Some(edition) => html! { code { (edition.revision_id) } },
        None => html! { (none) },
    };
    html! {
        @if let Some(code) = &attempt.code { p { (cause(code)) } }
        @if attempt.phase.is_open() {
            p { "Nadie ha anotado cómo terminó. La edición en uso sigue siendo la misma." }
        }
        @if let Some(seen) = &attempt.source_observation {
            @if !seen.missing_fields.is_empty() {
                p { "Le faltaban estas columnas a la fuente, " (seen.missing_fields.join(", ")) "." }
            }
            @if seen.expected.geometry_type != seen.observed_geometry {
                p { "La capa necesita " (shape(&seen.expected.geometry_type)) " y la fuente trajo " (shape(&seen.observed_geometry)) "." }
            }
        }
        (ui::more("Detalle del intento", ui::facts_lines([
            ("Edición anterior", edition(&attempt.prior, "No había")),
            ("Edición preparada", edition(&attempt.candidate, "No se alcanzó a preparar")),
            ("Anotado el", html! { (time::moment(attempt.recorded_at)) }),
            ("Intento", html! { code { (attempt.run_id) } }),
            ("Huella", html! { code { (attempt.sha256) } }),
        ])))
    }
}

/// The names the map services give to a kind of geometry.
fn shape(name: &str) -> &str {
    match name {
        "esriGeometryPoint" => "puntos",
        "esriGeometryPolygon" => "áreas",
        "esriGeometryPolyline" => "líneas",
        _ => "otro tipo de dibujo",
    }
}

/// Why an attempt stopped, in words.
fn cause(code: &str) -> &'static str {
    match code {
        "GEO_REFRESH_RECONCILED" => "Terminó bien, aunque Traza se detuvo antes de anotarlo.",
        "GEO_SOURCE_SCHEMA_CHANGED" => "La fuente ya no trae columnas que la capa necesita.",
        "GEO_SOURCE_GEOMETRY_CHANGED" => "La fuente cambió el tipo de dibujo.",
        "GEO_SOURCE_CHANGED" => "La fuente cambió mientras se leía.",
        "GEO_REUSE_TERMS_UNCONFIRMED" => {
            "La fuente no dice bajo qué condiciones se puede reutilizar."
        }
        "GEO_DEADLINE" => "Tardó más de lo permitido.",
        "GEO_ROWS_UNRECONCILED" => "No se pudo dar cuenta de todos los registros.",
        "GEO_POPULATION_FILE_CHANGED" => "El archivo de la proyección ya no es el que se revisó.",
        code if code.starts_with("GEO_POPULATION") => {
            "La tabla de población no coincidió con lo que se revisó."
        }
        code if code.starts_with("GEO_SOURCE") || code.starts_with("SOURCE") => {
            "La fuente no respondió como se esperaba."
        }
        _ => "Se detuvo antes de terminar.",
    }
}
