//! What the case rests on, with its source and the day it was read.

use std::borrow::Cow;

use serde_json::{Map, Value};
use traza_cases::{
    buyer::{Observation, OpportunityEvidence},
    policy,
    work::{Evidence, EvidenceKind},
};
use traza_kit::{fmt, time};
use traza_web::{
    Html, ToHtml, html,
    ui::{self, Column, Line, cell, num},
};

use super::{Part, compose::Writer, markup, words};
use crate::lists::matching::{Match, MatchStatus};

/// Rows of a nested list that are worth reading. The data file has the rest.
const ROWS: usize = 40;

pub fn part(sheet: &Writer) -> Option<Part> {
    let mut items: Vec<&Evidence> = sheet.contents.evidence.iter().collect();
    if items.is_empty() {
        return None;
    }
    let suppliers = sheet.contents.suppliers.iter().flat_map(|list| list.candidates.iter());
    let suppliers: Vec<&str> = suppliers.map(|item| &*item.evidence_id).collect();
    // Suppliers keep the order in which they were compared.
    items.sort_by_key(|item| {
        (place(item.kind), suppliers.iter().position(|id| *id == &*item.evidence_id))
    });
    Some(Part { name: "Evidencia", body: html! { @for item in items { (one(sheet, item)) } } })
}

/// Who it is comes first, then the lists, then the figures. The rules the case was judged by
/// come after what was found.
const fn place(kind: EvidenceKind) -> u8 {
    match kind {
        EvidenceKind::Directory => 0,
        EvidenceKind::Screening => 1,
        EvidenceKind::PrivateList => 2,
        EvidenceKind::Procurement => 3,
        EvidenceKind::Market | EvidenceKind::Survey | EvidenceKind::Scenario => 4,
        EvidenceKind::Investigation => 5,
        EvidenceKind::Policy => 6,
    }
}

/// The digest of a piece of evidence in its case. A comparison with a list of the workspace
/// goes without its entries and says the one it had with them.
pub fn seal(item: &Evidence) -> &str {
    let complete = item.payload.get("complete_sha256").and_then(Value::as_str);
    complete.unwrap_or(item.sha256.as_str())
}

/// `Directorio de empresas, leída el 24 dic 2026`.
pub fn source(item: &Evidence) -> String {
    let read = if item.kind == EvidenceKind::Policy { "fijada" } else { "leída" };
    format!("{}, {read} el {}", item.kind.label(), time::date(item.observed_at.local_date()))
}

fn one(sheet: &Writer, item: &Evidence) -> Html {
    html! {
        h3 { (item.title()) }
        p.source { (source(item)) }
        @if !item.complete { p { (ui::line_with(Line::Missing, "La fuente respondió solo una parte")) } }
        (body(sheet, item))
    }
}

fn body(sheet: &Writer, item: &Evidence) -> Html {
    let drawn = match item.kind {
        EvidenceKind::PrivateList => own_list(item),
        EvidenceKind::Procurement => {
            OpportunityEvidence::read(item).ok().map(|saved| purchases(&saved))
        }
        EvidenceKind::Policy => rules(item),
        _ => sheet.frame.cases.show(item).map(markup::still),
    };
    let named = |item: &Evidence| {
        // Its name is already its title.
        let mut fields = item.payload.clone();
        fields.retain(|name, value| name != "name" || value.as_str() != Some(&*item.title()));
        record(&fields, 0)
    };
    drawn.or_else(|| named(item)).unwrap_or_else(|| {
        html! {
            p { "No tiene datos para leer aquí. Está completa en el archivo de soportes." }
        }
    })
}

/// What a comparison with a list of the workspace proves. Who is on the list never leaves the
/// case, whoever this report reaches.
fn own_list(item: &Evidence) -> Option<Html> {
    let found: Match = serde_json::from_value(Value::Object(item.payload.clone())).ok()?;
    let line = match found.status {
        MatchStatus::Exact | MatchStatus::Names => Line::Review,
        MatchStatus::None if !found.list.review_overdue => Line::Rule,
        MatchStatus::None | MatchStatus::Unavailable => Line::Missing,
    };
    let compared = found.list.active_entries - found.list.expired_entries_excluded;
    Some(html! {
        p { (ui::line_with(line, found.status.label())) }
        (ui::facts([
            ("Lista propia", html! { (found.list.name) }),
            ("Versión", html! { (found.list.version) }),
            ("Entradas comparadas", html! { (fmt::int(compared)) }),
        ]))
        @if matches!(found.status, MatchStatus::Exact | MatchStatus::Names) {
            p.source { "Las entradas que coinciden son privadas y no salen en ningún informe. Se ven en el caso." }
        }
    })
}

fn rules(item: &Evidence) -> Option<Html> {
    let policy = policy::pinned(std::slice::from_ref(item)).ok().flatten()?;
    Some(html! {
        p { (policy.content.purpose) }
        (ui::table(["Lo que pide", "Exigencia", "Cómo se responde"]).rows(policy.content.checks.iter().map(|rule| {
            vec![cell(&*rule.label), cell(rule.requirement.label()), cell(rule.collection.label())]
        })))
    })
}

/// Public purchases exactly as they were published, and what their source leaves out.
fn purchases(saved: &OpportunityEvidence) -> Html {
    html! {
        (ui::table(["Entidad", "Qué compra", "Estado", "Fechas"]).rows(saved.chosen().map(|row: &Observation| {
            let place = [&row.buyer_city, &row.buyer_department].into_iter().flatten();
            let mut place: Vec<&str> = place.map(String::as_str).collect();
            place.dedup();
            vec![
                cell(html! {
                    @match &row.source_url {
                        Some(url) => a href=(url) { (row.buyer_name) },
                        None => strong { (row.buyer_name) },
                    }
                    small { (place.join(", ")) }
                    small { (row.record_id) }
                }),
                cell(&row.description),
                cell(row.source_status.as_deref().unwrap_or("Sin estado")),
                cell(html! {
                    @if let Some(day) = &row.reference_date { (published(day)) }
                    @if let Some(day) = &row.end_date { small { "Termina " (published(day)) } }
                }),
            ]
        })))
        @for limit in &saved.snapshot.limitations { p.source { (limit) } }
    }
}

/// The day of a published instant, or the text itself when it is not a date.
fn published(text: &str) -> String {
    text.get(..10).map_or_else(|| text.to_owned(), words::day)
}

/// Any other content: its plain values first, then what it nests. Nothing when no part of it
/// says something to a reader.
fn record(fields: &Map<String, Value>, depth: u8) -> Option<Html> {
    let fields: Vec<_> = fields.iter().filter(|(name, value)| readable(name, value)).collect();
    let plain: Vec<_> = fields
        .iter()
        .filter_map(|(name, value)| Some((heading(name), words::plain(name, value)?)))
        .collect();
    let nested = fields.iter().filter(|(_, value)| depth < 4 && !words::flat(value));
    let nested =
        nested.filter_map(|(name, inside)| Some((heading(name), value(inside, depth + 1)?)));
    let nested: Vec<_> = nested.collect();
    if plain.is_empty() && nested.is_empty() {
        return None;
    }
    // A record that only wraps another one has nothing of its own to announce.
    let wraps = plain.is_empty() && nested.len() == 1;
    Some(html! {
        @if !plain.is_empty() {
            (ui::facts_lines(plain.iter().map(|(name, value)| (name, html! { (value) }))))
        }
        @for (name, inside) in &nested {
            @if !wraps { h4 { (name) } }
            (inside)
        }
    })
}

/// What a reader finds behind a name. In evidence, candidates are possible matches.
fn heading(name: &str) -> Cow<'_, str> {
    if name == "candidates" { "Posibles coincidencias".into() } else { words::label(name) }
}

/// Identifiers and digests are for the data file, not for a reader.
fn readable(name: &str, value: &Value) -> bool {
    let machine = name.ends_with("_id") || name.ends_with("_ids") || name.contains("sha256");
    let empty = match value {
        Value::Null => true,
        Value::String(text) => text.trim().is_empty(),
        Value::Array(items) => items.is_empty(),
        Value::Object(fields) => fields.is_empty(),
        _ => false,
    };
    !(empty || machine && name != "tax_id" || name == "schema_version")
}

pub fn value(value: &Value, depth: u8) -> Option<Html> {
    let items = match value {
        Value::Object(fields) => return record(fields, depth),
        Value::Array(items) => items,
        other => return words::plain("", other).map(|text| html! { p { (text) } }),
    };
    let shown = &items[..items.len().min(ROWS)];
    let drawn = if items.iter().all(words::flat) {
        let texts: Vec<_> = shown.iter().filter_map(|item| words::plain("", item)).collect();
        (!texts.is_empty()).then(|| html! { ul { @for text in texts { li { (text) } } } })
    } else {
        rows(shown).or_else(|| {
            let parts: Vec<Html> =
                shown.iter().filter_map(|item| self::value(item, depth)).collect();
            (!parts.is_empty()).then(|| html! { @for part in parts { (part) } })
        })
    };
    let rest = items.len() - shown.len();
    drawn.map(|drawn| html! {
        (drawn)
        @if rest > 0 {
            p.source { "Hay " (fmt::int(rest as i64)) " más en el archivo de datos del informe." }
        }
    })
}

/// Records with the same few plain fields read better as a table.
fn rows(items: &[Value]) -> Option<Html> {
    const MOST: usize = 6;
    let items: Option<Vec<&Map<String, Value>>> = items.iter().map(Value::as_object).collect();
    let items = items?;
    let mut names: Vec<&String> = Vec::new();
    for (name, value) in
        items.iter().flat_map(|item| item.iter()).filter(|(name, value)| readable(name, value))
    {
        if !words::flat(value) {
            return None;
        }
        if !names.contains(&name) {
            names.push(name);
        }
    }
    if items.len() < 2 || !(2..=MOST).contains(&names.len()) {
        return None;
    }
    names.sort_by_key(|name| !["name", "label", "title"].contains(&name.as_str()));
    let number = |name: &str| {
        let mut values =
            items.iter().filter_map(|item| item.get(name)).filter(|value| !value.is_null());
        values.by_ref().all(Value::is_number)
    };
    let columns = names.iter().map(|name| {
        let title = heading(name).into_owned();
        if number(name) { Column::num(title) } else { Column::new(title) }
    });
    let cells = |item: &&Map<String, Value>| {
        let text = |name: &String| item.get(name).and_then(|value| words::plain(name, value));
        let one = |name: &&String| {
            if number(name) { num(text(name)) } else { cell(text(name).unwrap_or_default()) }
        };
        names.iter().map(one).collect()
    };
    Some(ui::table(columns).rows(items.iter().map(cells)).to_html())
}
