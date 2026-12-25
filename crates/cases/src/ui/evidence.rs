//! What the case rests on, as it was when someone kept it.

use std::collections::BTreeSet;

use serde_json::{Map, Value};
use traza_kit::{fmt, nit, time};
use traza_web::{
    Caller, Html, Out, Page, Path, Routes, html,
    ui::{self, Line, Tone, cell},
};

use super::Sheet;
use crate::{
    Cases,
    buyer::{Observation, OpportunityEvidence},
    policy, screening,
    work::{Evidence, EvidenceKind, Kind},
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/cases/{case}/evidencia", evidence)
}

async fn evidence(caller: Caller, Path(case): Path<String>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let (sheet, blocked) = caller.read(|tx| {
        let sheet = Sheet::open(tx, &case, cases)?;
        let blocked = cases.blocked(tx, &sheet.work)?;
        Ok((sheet, blocked))
    })?;
    let list = &sheet.work.evidence;
    Ok(sheet.page(html! {
        @if list.is_empty() {
            (ui::empty(
                "Este caso todavía no tiene evidencia",
                "Guárdala desde un comprador, una empresa, un territorio o una lista. Queda fija con su fecha.",
                html! {
                    (ui::btn("/customers", "Buscar compras públicas"))
                    @if sheet.work.kind == Kind::Market { (ui::btn("/markets", "Ver territorios")) }
                },
            ))
        } @else {
            div.stack { @for item in list { (record(cases, item, &blocked)) } }
        }
    }))
}

fn record(cases: &Cases, item: &Evidence, blocked: &BTreeSet<String>) -> Html {
    let paused = blocked.contains(item.evidence_id.as_str());
    html! {
        section id=(item.evidence_id) {
            h2 { (item.title()) }
            div.row {
                span { (item.kind.label()) }
                span.muted { "Leída el " (time::moment(item.observed_at)) }
                @if item.complete { (ui::line(Line::Literal)) }
                @else { (ui::line_with(Line::Missing, "Respuesta incompleta")) }
            }
            @if paused {
                (ui::note(Tone::Warn, "Fuente en pausa", "Quien opera las fuentes la suspendió. No se puede usar para decidir hasta que vuelva."))
            }
            (body(cases, item))
            (ui::more("Procedencia y huella", ui::facts_lines([
                ("Fuente", html! { (item.source_identity) }),
                ("Versión de la fuente", html! { (item.source_revision) }),
                ("SHA-256", html! { code { (item.sha256) } }),
            ])))
        }
    }
}

fn body(cases: &Cases, item: &Evidence) -> Html {
    if let Some(drawn) = cases.show(item) {
        return drawn;
    }
    match item.kind {
        EvidenceKind::Procurement => match OpportunityEvidence::read(item) {
            Ok(saved) => purchases(saved.chosen()),
            Err(_) => fields(&item.payload),
        },
        EvidenceKind::Policy => match policy::pinned(std::slice::from_ref(item)) {
            Ok(Some(policy)) => html! {
                p { (policy.content.purpose) }
                p { a href={ "/policies/" (policy.policy_id) } { "Abrir la política" } }
            },
            _ => fields(&item.payload),
        },
        EvidenceKind::Screening => answer(item),
        _ => fields(&item.payload),
    }
}

/// What an official list answered and the names it brought.
fn answer(item: &Evidence) -> Html {
    let (_, outcome) = screening::reading(item.list_status().unwrap_or_default());
    let found = item.payload.get("check").and_then(|check| check["candidates"].as_array());
    let names: Vec<_> =
        found.into_iter().flatten().filter_map(|one| one["name"].as_str()).collect();
    html! {
        p { (outcome.label()) }
        @if !names.is_empty() { ul { @for name in names { li { (name) } } } }
        (complete(&item.payload))
    }
}

/// Public records exactly as published.
pub(super) fn purchases<'a>(rows: impl IntoIterator<Item = &'a Observation>) -> Html {
    let columns = ["Entidad", "Qué compra", "Dónde", "Estado", "Fechas"];
    html! {
        (ui::table(columns).rows(rows.into_iter().map(|row| {
            let place: Vec<_> = [&row.buyer_city, &row.buyer_department].into_iter().flatten().cloned().collect();
            vec![
                cell(html! {
                    @match &row.source_url {
                        Some(url) => a href=(url) target="_blank" rel="noopener noreferrer" { (row.buyer_name) },
                        None => strong { (row.buyer_name) },
                    }
                    small { (row.record_id) }
                }),
                cell(&row.description),
                cell(place.join(", ")),
                cell(row.source_status.as_deref().unwrap_or("Sin estado")),
                cell(html! {
                    @if let Some(day) = &row.reference_date { (short(day)) }
                    @if let Some(day) = &row.end_date { small { "Termina " (short(day)) } }
                }),
            ]
        })))
    }
}

/// The date part of a published instant, or the text when it is not a date.
pub(super) fn short(value: &str) -> String {
    value
        .get(..10)
        .and_then(|day| day.parse().ok())
        .map_or_else(|| value.to_owned(), |day: chrono::NaiveDate| time::date(day))
}

/// Names people know, for the plain values that several sources share.
const KNOWN: [(&str, &str); 14] = [
    ("name", "Nombre"),
    ("title", "Título"),
    ("tax_id", "NIT"),
    ("identifier_masked", "NIT publicado"),
    ("city", "Ciudad"),
    ("department", "Departamento"),
    ("address", "Dirección"),
    ("activity", "Actividad económica"),
    ("status", "Estado publicado"),
    ("indicator", "Indicador"),
    ("value", "Valor"),
    ("unit", "Unidad"),
    ("period", "Periodo"),
    ("published_at", "Publicado"),
];

/// Any other content: what people recognise first and the complete record folded.
fn fields(payload: &Map<String, Value>) -> Html {
    let known = KNOWN.iter().filter_map(|(name, label)| {
        let value = scalar(payload.get(*name)?)?;
        let value = if *name == "tax_id" { nit::display(&value) } else { value };
        Some((*label, html! { (value) }))
    });
    html! {
        (ui::facts_lines(known))
        (complete(payload))
    }
}

fn complete(payload: &Map<String, Value>) -> Html {
    ui::more(
        "Registro completo, tal como se guardó",
        html! {
            pre { (serde_json::to_string_pretty(payload).unwrap_or_default()) }
        },
    )
}

fn scalar(value: &Value) -> Option<String> {
    match value {
        Value::String(text) if !text.is_empty() => Some(text.clone()),
        Value::Bool(value) => Some(if *value { "Sí" } else { "No" }.into()),
        Value::Number(number) => Some(number.as_i64().map_or_else(|| number.to_string(), fmt::int)),
        _ => None,
    }
}
