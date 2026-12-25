//! A class of source: what each row is, which facts its tables usually bring and who publishes them.

use std::collections::HashMap;

use traza_kit::{Error, Identifier, Str, fmt};
use traza_web::{
    Caller, Html, Out, Path, html,
    ui::{self, Page, Section},
};

use super::{
    layers_origin,
    list::{item, rows},
    lower, tables_origin,
};
use crate::{
    atlas::{At, Atlas, Sort, atlas},
    browse::{self, Filters, Found, Order},
    model::{Record, Role, model},
    phrase::{Phrase, phrase},
};

/// Facts, places and offices listed before the rest is folded.
const FACTS: usize = 18;
const PLACES: usize = 10;
const TABLES: usize = 8;

pub async fn class(_: Caller, Path(id): Path<Identifier>) -> Out<Page> {
    let missing = || Error::missing("SOURCE_CLASS_NOT_FOUND", "Esa clase no está en el Atlas.");
    let record = model().record(&id).ok_or_else(missing)?;
    let atlas = atlas()?;
    let filters = Filters {
        class: Some(Str::clip(record.id)),
        order: Some(Order::Rows),
        ..Filters::default()
    };
    let found = browse::find(&filters)?;
    let maps = found.facets.sorts.iter().find(|(sort, _)| *sort == Sort::Layer);
    let maps = maps.map_or(0, |(_, count)| *count);
    let all = format!("/sources?clase={}", record.id);
    Ok(Page::new(record.label, Section::Atlas)
        .crumb("/sources", "Atlas de fuentes")
        .crumb(format!("/sources?tema={}", record.topic.id), record.topic.label)
        .lead(html! {
            "Cada fila es " (record.row) ". "
            @match found.tables.len() {
                0 => "Ninguna tabla lo publica",
                1 => "Una tabla lo publica",
                tables => { (fmt::int(tables as i64)) " tablas lo publican" }
            }
            @if found.rows > 0 { ", con " (rows(found.rows)) }
            @if maps > 0 { ", y " (fmt::count(maps as i64, "mapa lo dibuja", "mapas lo dibujan")) }
            "."
        })
        .actions(ui::btn(&all, "Ver todas sus fuentes"))
        .style("atlas.css")
        .body(html! {
            div.split {
                div.stack.sections {
                    (facts(atlas, record, &found.tables))
                    (largest(atlas, &found))
                }
                aside.stack { (keys(record, &found)) (offices(&found)) (places(record, &found)) }
            }
        })
        .origin(tables_origin())
        .origin(layers_origin()))
}

/// What the tables of the class say, with how many of them say it.
fn facts(atlas: &Atlas, record: &'static Record, tables: &[usize]) -> Html {
    let mut said: HashMap<&str, (usize, Phrase)> = HashMap::new();
    for table in tables {
        let mut seen: Vec<&str> = Vec::new();
        for column in &atlas.readings[*table].columns {
            let target = column.target.as_str();
            if column.role() == Some(Role::Tech) || seen.contains(&target) {
                continue;
            }
            let Some(phrase) = phrase(column, Some(record.thing)) else { continue };
            seen.push(target);
            said.entry(target).or_insert((0, phrase)).0 += 1;
        }
    }
    let mut said: Vec<(usize, Phrase)> = said.into_values().collect();
    said.sort_by(|a, b| b.0.cmp(&a.0).then_with(|| a.1.text.cmp(&b.1.text)));
    // A fact that a single table brings does not describe a class of many.
    let least = if tables.len() > 6 { 2 } else { 1 };
    said.retain(|(count, _)| *count >= least);
    if said.is_empty() {
        return html! {};
    }
    let total = tables.len().max(1) as f64;
    let rows: Vec<_> = said
        .into_iter()
        .take(60)
        .map(|(count, phrase)| {
            let detail = phrase.detail.map(|detail| format!(" ({})", lower(&detail)));
            let detail = detail.unwrap_or_default();
            let share = count as f64 / total * 100.0;
            (format!("{}{detail}", phrase.text), None, share, fmt::int(count as i64))
        })
        .collect();
    let (first, rest) = rows.split_at(rows.len().min(FACTS));
    html! {
        section {
            h2 { "Qué suelen decir" }
            p { "Número de tablas que traen cada dato, sin importar cómo lo llame cada entidad." }
            (ui::figure_list(first))
            @if !rest.is_empty() { (ui::more("Ver los menos comunes", ui::figure_list(rest))) }
        }
    }
}

fn largest(atlas: &Atlas, found: &Found) -> Html {
    let tables = found.entries.iter().filter(|entry| matches!(entry.at, At::Table(_)));
    let tables: Vec<_> = tables.take(TABLES).collect();
    let others = found.entries.iter().filter(|entry| !matches!(entry.at, At::Table(_)));
    html! {
        section {
            h2 { @if tables.is_empty() { "Sus fuentes" } @else { "Las más grandes" } }
            @if tables.is_empty() {
                (ui::items(others.take(TABLES).map(|entry| item(atlas, entry))))
            } @else {
                (ui::items(tables.into_iter().map(|entry| item(atlas, entry))))
            }
        }
    }
}

fn keys(record: &Record, found: &Found) -> Html {
    html! {
        h2 { "Con qué se cruzan" }
        @if found.facets.keys.is_empty() {
            p.muted { "Ninguna trae un código que otra tabla también use." }
        } @else {
            ul.plain-list {
                @for (hub, count) in &found.facets.keys {
                    li {
                        a href=(format!("/sources?clase={}&llave={}", record.id, hub.id)) { (hub.label) }
                        small { (fmt::count(*count as i64, "tabla", "tablas")) }
                    }
                }
            }
        }
    }
}

fn offices(found: &Found) -> Html {
    html! {
        h2 { "Quién las publica" }
        ul.plain-list {
            @for (office, count) in found.facets.offices.iter().take(PLACES) {
                @let query = url::form_urlencoded::Serializer::new(String::new()).append_pair("entidad", office).finish();
                li { a href={ "/sources?" (query) } { (office) } small { (fmt::count(*count as i64, "fuente", "fuentes")) } }
            }
        }
        @if found.facets.offices.len() > PLACES {
            p.muted { "Y otras " (fmt::int((found.facets.offices.len() - PLACES) as i64)) " entidades." }
        }
    }
}

fn places(record: &Record, found: &Found) -> Html {
    html! {
        @if !found.facets.places.is_empty() {
            h2 { "Dónde" }
            ul.plain-list {
                @for (place, count) in found.facets.places.iter().take(PLACES) {
                    li {
                        a href=(format!("/sources?clase={}&lugar={}", record.id, place.code)) { (place.name) }
                        small { (fmt::count(*count as i64, "fuente", "fuentes")) }
                    }
                }
            }
        }
    }
}
