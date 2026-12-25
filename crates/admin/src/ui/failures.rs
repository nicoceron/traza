//! What did not work: the whole list, and one failure with what is known about it.

use std::collections::{BTreeMap, BTreeSet};

use serde::Deserialize;
use traza_cases::Cases;
use traza_kit::{Error, Result, error, time, unchecked};
use traza_source::usage::Outcome;
use traza_web::{
    Caller, Html, Out, Page, Path, Query, Routes, ToHtml, html,
    ui::{self, Column, Section},
};

use super::{address, called, help::href, words};
use crate::{
    acting::Acting,
    failure::{self, Failed},
    support,
};

const MANY: usize = 25;

pub(super) fn routes() -> Routes {
    Routes::new().page("/support/fallas", list).page("/support/fallas/{trace}", page)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    cursor: Option<String>,
}
unchecked!(Asked);

/// A failure with what its row says about it.
pub(super) struct Row {
    failed: Failed,
    /// Who saw it, only for whoever sees the ones of everybody.
    who: Option<String>,
    /// The request that somebody already made about it.
    request: Option<String>,
}

/// An action and the run that it started are one row, about the run.
pub(super) fn rows(by: &Acting, mut failed: Vec<Failed>) -> Result<Vec<Row>> {
    let runs = failed.iter().filter(|one| one.ran()).map(|one| one.trace_id.clone());
    let runs: BTreeSet<String> = runs.collect();
    failed.retain(|one| one.ran() || !runs.contains(&one.trace_id));
    let traces: Vec<&str> = failed.iter().map(|failed| failed.trace_id.as_str()).collect();
    let mut asked: BTreeMap<String, String> = support::about(by, &traces)?;
    let row = |failed: Failed| {
        let who = by.answers.then(|| called(by.tx, &failed.principal_id)).transpose()?;
        Ok(Row { request: asked.remove(&failed.trace_id), who, failed })
    };
    failed.into_iter().map(row).collect()
}

pub(super) fn table(rows: &[Row]) -> impl ToHtml {
    let everybody = rows.iter().any(|row| row.who.is_some());
    let mut columns = vec![Column::new("Qué pasó"), Column::new("Cuándo")];
    if everybody {
        columns.push(Column::new("A quién"));
    }
    columns.push(Column::fit("Solicitud"));
    ui::table(columns).caption("Lo más reciente primero").rows(rows.iter().map(|row| {
        let failed = &row.failed;
        let mut cells = vec![
            ui::cell(html! {
                @if everybody { a href={ "/support/fallas/" (failed.trace_id) } { (words::failed(failed)) } }
                @else { (words::failed(failed)) }
                small { (words::reason(failed)) }
            }),
            ui::cell(time::moment(failed.occurred_at)),
        ];
        cells.extend(row.who.as_ref().map(ui::cell));
        cells.push(ui::cell(html! { (action(row, everybody)) }));
        cells
    }))
}

/// What to do about a failure. Whoever answers does not ask on behalf of somebody else.
fn action(row: &Row, everybody: bool) -> Html {
    html! {
        @if let Some(request) = &row.request { (ui::small_btn(&href(request), "Ver la solicitud")) }
        @else if !everybody { (ui::small_btn(&ask(&row.failed), "Pedir ayuda")) }
    }
}

fn ask(failed: &Failed) -> String {
    address("/support/nueva", &[("traza", Some(&failed.trace_id))])
}

async fn list(caller: Caller, Query(asked): Query<Asked>) -> Out<Page> {
    let (rows, more) = caller.read(|tx| {
        let by = Acting::own(tx)?;
        let failed = failure::list(&by, asked.cursor.as_deref(), MANY)?;
        Ok((rows(&by, failed.items)?, failed.next_cursor))
    })?;
    let lead = if caller.can("support:triage") {
        "Páginas, acciones y consultas de este espacio de trabajo que no terminaron bien."
    } else {
        "Páginas, acciones y consultas tuyas que no terminaron bien."
    };
    Ok(Page::new("Lo que falló", Section::None).crumb("/support", "Ayuda").lead(lead).body(html! {
        @if rows.is_empty() {
            p { "No hay fallas guardadas. Si algo no te funciona, " a href="/support/nueva" { "pide ayuda" } " y cuéntalo." }
        } @else { (table(&rows)) }
        (ui::pager(more.as_deref()))
        p.muted { "Traza guarda qué parte falló y cuándo. No guarda lo que escribiste ni lo que buscabas." }
    }))
}

async fn page(caller: Caller, Path(trace): Path<String>) -> Out<Page> {
    let (row, case) = caller.read(|tx| {
        let by = Acting::own(tx)?;
        let failed = failure::find(&by, &trace)?.ok_or_else(|| {
            Error::missing("FAILURE_NOT_FOUND", "Esa falla no está entre las que Traza guarda.")
        })?;
        let cases = caller.get::<Cases>();
        // The case may have been restricted after the failure.
        let case = failed.case_id.as_deref().and_then(|case| cases.get(tx, case, None).ok());
        let case = case.map(|work| (work.case_id.to_string(), work.title.to_string()));
        let row = rows(&by, vec![failed])?.pop().ok_or_else(|| Error::internal("no failure"))?;
        Ok((row, case))
    })?;
    let failed = &row.failed;
    let mine = failed.principal_id == caller.viewer.principal;
    let limited = failed.outcome == Some(Outcome::Refused) && caller.can("usage:read");
    let mut about = vec![("Cuándo", html! { (time::moment(failed.occurred_at)) })];
    about.extend(row.who.as_ref().map(|who| ("A quién", html! { (who) })));
    about.extend(case.map(|(id, title)| {
        ("Caso", html! { a href=(traza_cases::ui::href(&id, "")) { (title) } })
    }));
    Ok(Page::new(words::failed(failed), Section::None)
        .crumb("/support", "Ayuda")
        .crumb("/support/fallas", "Lo que falló")
        .lead(format!("{}.", words::reason(failed)))
        .body(html! {
            div.stack.narrow {
                section { h2 { "Sobre esta falla" } (ui::facts_lines(about)) }
                @if row.who.is_some() {
                    section {
                        h2 { "Datos técnicos" }
                        (ui::facts_lines(technical(failed)))
                        p.muted { "Con la referencia encuentras esta falla en los registros de la instalación." }
                    }
                }
                div.row {
                    @if let Some(request) = &row.request { (ui::btn(&href(request), "Ver la solicitud")) }
                    @else if mine { (ui::btn(&ask(failed), "Pedir ayuda con esto")) }
                    @else { p { "Nadie ha pedido ayuda con esta falla." } }
                    @if limited { (ui::btn("/usage", "Ver los límites de consumo")) }
                }
            }
        }))
}

/// What whoever runs Traza needs to look for a failure in its records.
pub(super) fn technical(failed: &Failed) -> Vec<(&'static str, Html)> {
    let mut rows = vec![
        (
            "Referencia",
            html! {
                code { (failed.trace_id) } br;
                (ui::copy(&failed.trace_id, "Copiar la referencia"))
            },
        ),
        ("Operación", html! { code { (failed.operation) } }),
    ];
    if let Some(status) = failed.status_code {
        rows.push(("Respuesta", html! { (status) }));
    }
    if let Some(name) = &failed.error_code {
        rows.push((
            "Código",
            html! {
                code { (name) }
                @if let Some(text) = error::explain(name) { br; span.muted { (text) } }
            },
        ));
    }
    rows
}
