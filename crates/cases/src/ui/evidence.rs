//! What the case rests on, as it was when someone kept it.

use std::collections::BTreeSet;

use serde::Deserialize;
use serde_json::{Map, Value};
use traza_kit::{Result, fmt, nit, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, on_paper,
    ui::{self, Line, Tone, cell},
};

use super::{Sheet, back};
use crate::{
    Cases,
    buyer::{Observation, OpportunityEvidence},
    directory, identity,
    identity::{MappingView, Status},
    policy, screening,
    work::{AtRevision, Evidence, EvidenceKind, Kind},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/cases/{case}/evidencia", evidence)
        .form("/cases/{case}/directorio", read_again)
}

async fn evidence(caller: Caller, Path(case): Path<String>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let (sheet, blocked, compared) = caller.read(|tx| {
        let sheet = Sheet::open(tx, &case, cases)?;
        let blocked = cases.blocked(tx, &sheet.work)?;
        Ok((sheet, blocked, cases.mappings_of(tx, &case)?))
    })?;
    let list = &sheet.work.evidence;
    let company = identity::company(&sheet.work).map(|item| &item.evidence_id);
    let again = directory::records(&sheet.work).next().is_some()
        && caller.can("case:write")
        && caller.can("entity:read");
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
            div.stack {
                @for item in list {
                    @let own = company == Some(&item.evidence_id);
                    (record(cases, item, &blocked, html! { @if own { (comparisons(&case, &compared)) } }))
                }
                @if again { (read_again_dialog(&sheet)) }
            }
        }
    }))
}

/// How often this company was compared with other records, and where to do it.
fn comparisons(case: &str, compared: &[MappingView]) -> Html {
    if on_paper() {
        let place = |view: &MappingView| format!("/identity/{}", view.record.mapping_id);
        return html! {
            @for view in compared { p { a href=(place(view)) { "Comparación de " (view.title()) } } }
        };
    }
    let open = |view: &&MappingView| !view.current() || view.record.status == Status::Unresolved;
    let waiting = compared.iter().filter(open).count() as i64;
    html! {
        div.row {
            (ui::small_btn(&format!("/identity?case_id={case}"), "Comparar con otros registros"))
            @if !compared.is_empty() {
                span.muted {
                    (fmt::count(compared.len() as i64, "comparación", "comparaciones"))
                    @if waiting > 0 { ", " (waiting) " por decidir" }
                }
            }
        }
    }
}

fn read_again_dialog(sheet: &Sheet) -> Html {
    let chosen = if sheet.work.kind == Kind::Shortlist {
        "la selección"
    } else {
        "las respuestas de las listas"
    };
    html! {
        div.row { (ui::button_dialog("releer", "Volver a leer el directorio", "small")) }
        (ui::dialog("releer", "Volver a leer el directorio", sheet.form("directorio", html! {
            p { "Traza lee otra vez " (fmt::count(directory::records(&sheet.work).count() as i64, "registro", "registros")) " del directorio de empresas." }
            p.muted { "Si alguno cambió, las verificaciones, " (chosen) " y la decisión empiezan de nuevo." }
            (ui::submit("Leer el directorio"))
        })))
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ReadAgain {
    revision: i64,
}
unchecked!(ReadAgain);

async fn read_again(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<ReadAgain>,
) -> Out<Response> {
    let cases = caller.get::<Cases>();
    let body = AtRevision { expected_revision: form.revision };
    let request = directory::directory_request(&case, &body);
    let (work, done) = caller
        .read(|tx| Ok((cases.get(tx, &case, None)?, cases.operation(tx, &key, &request)?)))?;
    let saved = match done {
        Some(done) => done,
        None => {
            caller.require("entity:read")?;
            crate::same_version(work.revision, form.revision)?;
            let ids = directory::records(&work).map(|item| crate::ident(&item.source_identity));
            let ids: Vec<_> = ids.collect::<Result<_>>()?;
            let found = cases.companies(&caller, &ids).await?;
            caller.write(|tx| cases.capture_directory(tx, &case, &body, found, &key))?
        }
    };
    let message = if saved.reopened_reason.is_some() {
        "El registro cambió. Lo que dependía de él empieza de nuevo"
    } else {
        "El registro sigue igual"
    };
    Ok(back(&case, "evidencia", message))
}

fn record(cases: &Cases, item: &Evidence, blocked: &BTreeSet<String>, actions: Html) -> Html {
    let paused = blocked.contains(item.evidence_id.as_str());
    let (read, origin) = match item.kind {
        EvidenceKind::Scenario => ("Calculado el ", ui::line_with(Line::Rule, "Calculado")),
        _ => ("Leída el ", ui::line(Line::Literal)),
    };
    html! {
        section id=(item.evidence_id) {
            h2 { (item.title()) }
            div.row {
                span { (item.kind.label()) }
                span.muted { (read) (time::moment(item.observed_at)) }
                @if item.complete { (origin) }
                @else { (ui::line_with(Line::Missing, "Respuesta incompleta")) }
            }
            @if paused {
                (ui::note(Tone::Warn, "Fuente en pausa", "Quien opera las fuentes la suspendió. No se puede usar para decidir hasta que vuelva."))
            }
            (body(cases, item))
            @if !on_paper() {
                p { a href={ "problemas?evidencia=" (item.evidence_id) } { "Ver o reportar un problema con esta evidencia" } }
            }
            (ui::more("Procedencia y huella", ui::facts_lines([
                ("Fuente", html! { (item.source_identity) }),
                ("Versión de la fuente", html! { (item.source_revision) }),
                ("SHA-256", html! { code { (item.sha256) } }),
            ])))
            (actions)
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
        (ui::table(columns).label("Compras publicadas").rows(rows.into_iter().map(|row| {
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
    // The hidden form of a NIT says nothing beside the complete one.
    let whole = payload.contains_key("tax_id");
    let shown = KNOWN.iter().filter(|(name, _)| !(whole && *name == "identifier_masked"));
    let known = shown.filter_map(|(name, label)| {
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
