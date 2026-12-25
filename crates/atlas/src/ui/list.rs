//! Finds a source among everything the State publishes.

use traza_access::plan::{self, Product};
use traza_kit::{At as Instant, fmt, time};
use traza_web::{
    Caller, Html, Out, Query, Response,
    axum::response::IntoResponse,
    html, redirect,
    ui::{self, Choice, Item, Page, Section, Tone},
};

use super::{layers_origin, tables_origin};
use crate::{
    asset,
    atlas::{At, Atlas, Entry, atlas},
    browse::{self, Facets, Filters, Found, Order},
    relief,
};

const EXAMPLES: [&str; 5] =
    ["contratos SECOP", "homicidios Cali", "precio de la gasolina", "colegios Bogotá", "páramos"];

pub async fn list(caller: Caller, Query(ask): Query<Filters>) -> Out<Response> {
    if let Some(old) = &ask.asset {
        let known = asset::find(old).map(|(_, entry)| entry.href());
        return Ok(redirect(known.unwrap_or_else(|| "/sources".into())));
    }
    let atlas = atlas()?;
    let found = browse::find(&ask)?;
    let query = ask.q.as_deref().unwrap_or_default();
    Ok(Page::new("Atlas de fuentes", Section::Atlas)
        .lead(html! {
            "Las " (fmt::int(atlas.entries.len() as i64))
            " fuentes de datos que publica el Estado. Aquí ves de quién son, qué significa cada columna y con qué se cruzan."
        })
        .actions(html! {
            @if plan::opens(&caller, Product::Everything) {
                (ui::btn("/sources/rastro", "Seguir una empresa"))
            }
            (ui::link_btn("/metodo", "Cómo se hizo"))
        })
        .style("atlas.css")
        .body(ui::swap_form("/sources", "#fuentes", html! {
            div.stack {
                div.search {
                    input type="search" name="q" value=(query) aria-label="Buscar una fuente"
                        placeholder="Un tema, una entidad, un municipio o el código de una tabla"
                        autocomplete="off" spellcheck="false" maxlength="200";
                    button.btn.main type="submit" { "Buscar" }
                }
                div.stack.atlas id="fuentes" {
                    @if !ask.narrow() { (examples()) }
                    (relief::profile(ask.narrow().then_some(&found.tables)))
                    (filters(&ask, &found.facets))
                    (results(atlas, &ask, &found))
                }
            }
        }))
        .origin(tables_origin())
        .origin(layers_origin())
        .into_response())
}

fn examples() -> Html {
    html! {
        p.examples {
            "Prueba con "
            @for (index, example) in EXAMPLES.iter().enumerate() {
                @if index > 0 { ", " }
                a href={ "/sources?" (url::form_urlencoded::Serializer::new(String::new()).append_pair("q", example).finish()) } { (example) }
            }
        }
    }
}

/// Every filter with how many sources each value would leave.
fn filters(ask: &Filters, facets: &Facets) -> Html {
    let field = |name: &str, label: &str, all: &str, choices: Vec<Choice>, now: Option<&str>| {
        let mut choices = choices;
        // The current value stays even when the other filters leave nothing in it.
        if let Some(now) = now.filter(|now| !choices.iter().any(|choice| choice.value == **now)) {
            choices.push(Choice::new(now, format!("{now} (0)")));
        }
        ui::select(name, label, choices).optional().placeholder(all).maybe(now)
    };
    let choice = |value: &str, label: &str, count: usize| {
        Choice::new(value, format!("{label} ({})", fmt::int(count as i64)))
    };
    let places = facets.places.iter().map(|(place, count)| choice(place.code, &place.name, *count));
    let mut places: Vec<Choice> = places.collect();
    places.sort_by_cached_key(|choice| traza_kit::text::fold(&choice.label));
    let place = ask.place.as_deref();
    if let Some(within) =
        place.and_then(|code| traza_territory::places::get(&code[..code.len().min(2)]))
    {
        places.insert(0, Choice::new(within.code, format!("Todo {}", within.short())));
    }
    let more =
        ask.sort.is_some() || ask.key.is_some() || ask.fresh.is_some() || ask.terms.is_some();
    html! {
        div.filters {
            (field("tema", "Tema", "Todos",
                facets.topics.iter().map(|(topic, n)| choice(topic.id, topic.label, *n)).collect(),
                ask.topic.as_deref()))
            (field("clase", "Clase", "Todas",
                facets.classes.iter().map(|(class, n)| choice(class.id, class.label, *n)).collect(),
                ask.class.as_deref()))
            (field("lugar", "Lugar", "Todo el país", places, place))
            (ui::select("orden", "Orden", ui::choices(Order::ALL.iter().map(|o| (o.as_str(), o.label()))))
                .value(ask.order.unwrap_or(Order::Useful)))
        }
        details.more open[more] {
            summary { "Más filtros" }
            div.filters {
                (field("tipo", "Tipo", "Todos",
                    facets.sorts.iter().map(|(sort, n)| choice(sort.as_str(), sort.label(), *n)).collect(),
                    ask.sort.map(|sort| sort.as_str())))
                (field("llave", "Se cruza por", "Cualquier dato",
                    facets.keys.iter().map(|(hub, n)| choice(hub.id, hub.label, *n)).collect(),
                    ask.key.as_deref()))
                (field("fecha", "Último cambio", "Cualquier fecha",
                    facets.fresh.iter().map(|(fresh, n)| choice(fresh.as_str(), fresh.label(), *n)).collect(),
                    ask.fresh.map(|fresh| fresh.as_str())))
                (field("licencia", "Licencia", "Todas",
                    facets.terms.iter().map(|(terms, n)| choice(terms.id(), terms.label(), *n)).collect(),
                    ask.terms.as_deref()))
            }
        }
        @if let Some(office) = ask.office.as_deref() {
            input type="hidden" name="entidad" value=(office);
        }
    }
}

fn results(atlas: &Atlas, ask: &Filters, found: &Found) -> Html {
    if found.total == 0 {
        return ui::empty(
            "Ninguna fuente cumple todo eso",
            "Quita un filtro o escribe otra palabra. Si buscas un dato de una empresa, usa el buscador de arriba.",
            ui::btn("/sources", "Ver todas las fuentes"),
        );
    }
    html! {
        section.stack.tight aria-label="Resultados" {
            div.row.between {
                h2 aria-live="polite" {
                    (fmt::count(found.total as i64, "fuente", "fuentes"))
                    @if found.rows > 0 { ", con " (rows(found.rows)) }
                }
                @if ask.narrow() { a href="/sources" { "Quitar filtros" } }
            }
            @if let Some(office) = ask.office.as_deref() {
                p { "Publicadas por " strong { (office) } }
            }
            @if found.partial {
                (ui::note(Tone::Info, "", "Ninguna fuente dice todas esas palabras. Estas dicen algunas."))
            }
            (ui::items(found.entries.iter().map(|entry| item(atlas, entry))))
            (ui::pager_for(found.page, found.pages))
        }
    }
}

/// A source in a list.
pub fn item(atlas: &Atlas, entry: &Entry) -> Item {
    let class = entry.record.map_or("Sin clase todavía", |record| record.label);
    let place = entry.place.map(|place| format!(". {}", place.full())).unwrap_or_default();
    let mut item = Item::new(entry.href(), entry.title.clone()).body(format!("{class}{place}"));
    if !entry.publisher.is_empty() {
        item = item.meta(&entry.publisher);
    }
    match entry.at {
        At::Table(_) => item = item.meta(rows(entry.rows)),
        At::Layer(at) => {
            item = item.meta(atlas.layers[at].kind.label());
            if let Some(scale) = atlas.maps[at].scale {
                item = item.meta(format!("Escala 1:{}", fmt::int(scale)));
            }
            if let Some(year) = atlas.maps[at].year {
                item = item.meta(year);
            }
        }
        At::Portal(at) => item = item.meta(atlas.portals[at].access.label()),
    }
    if let Some(changed) = changed(entry) {
        item = item.meta(changed);
    }
    item
}

/// `5,6 millones de filas`, `1 fila`.
pub fn rows(count: i64) -> String {
    let text = relief::short(count);
    let of = if text.ends_with("illones") || text.ends_with("illón") { "de " } else { "" };
    format!("{text} {of}{}", if count == 1 { "fila" } else { "filas" })
}

/// How long ago its rows changed, counted from today.
fn changed(entry: &Entry) -> Option<String> {
    let day = entry.updated?.and_hms_opt(17, 0, 0)?.and_utc();
    Some(format!("Cambió {}", time::relative(Instant::new(day), Instant::now())))
}
