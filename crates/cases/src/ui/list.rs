//! Every case of the workspace.

use serde::Deserialize;
use traza_kit::{Str, fmt, text::excerpt, time, unchecked};
use traza_web::{
    Caller, Html, Out, Page, Query, Routes, html, options,
    ui::{self, Item, Section, Tone},
};

use super::words;
use crate::{
    Cases, WorkFilter, drafts,
    folder::VISIBLE,
    offboard,
    work::{Kind, Revision},
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/cases", cases)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Filters {
    #[serde(default)]
    q: Str<0, 120>,
    tipo: Option<Kind>,
    cursor: Option<String>,
}
unchecked!(Filters);

async fn cases(caller: Caller, Query(filters): Query<Filters>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let filter =
        WorkFilter { query: filters.q.to_string(), kind: filters.tipo, ..WorkFilter::default() };
    let first = filters.cursor.is_none() && filters.q.is_empty() && filters.tipo.is_none();
    if caller.read(offboard::closed)? {
        return Ok(closed(&caller));
    }
    let (page, names, saved, left) = caller.read(|tx| {
        let page = cases.revisions(tx, &filter, filters.cursor.as_deref(), 25)?;
        let saved = if first { unstarted(tx)? } else { Vec::new() };
        let left = first && drafts::waiting(tx)?;
        Ok((page, tx.names()?, saved, left))
    })?;
    let list = html! {
        div id="casos" .stack {
            @if page.items.is_empty() {
                @if first && saved.is_empty() {
                    (ui::empty(
                        "Abre tu primer caso",
                        "Un caso guarda una pregunta, la evidencia que encontraste y la decisión que tomaste con ella.",
                        ui::main_btn("/cases/nuevo", "Abrir un caso"),
                    ))
                } @else if !first {
                    (ui::empty("Ningún caso coincide", "Prueba con otra palabra o quita el filtro.", ui::btn("/cases", "Ver todos")))
                }
            } @else {
                (ui::items(page.items.iter().map(|work| entry(work, names.of(&work.content.owner)))))
                (ui::pager(page.next_cursor.as_deref()))
            }
        }
    };
    Ok(Page::new("Casos", Section::Cases)
        .lead("Cada caso guarda una pregunta, su evidencia y la decisión que tomaste con ella.")
        .actions(html! {
            @if caller.can("case:create") { (ui::main_btn("/cases/nuevo", "Abrir un caso")) }
            (ui::btn("/review-queue", "Ver lo que falta por revisar"))
            @if caller.can("case:lifecycle") { (ui::btn("/lifecycle", "Conservación")) }
        })
        .body(html! {
            @if left {
                (ui::note(Tone::Info, "Dejaste algo a medio escribir", html! {
                    a href="/drafts" { "Ver tus textos sin guardar" }
                }))
            }
            (ui::swap_form("/cases", "#casos", html! {
                div.filters {
                    (ui::search("q", "Buscar por título").value(&filters.q).placeholder("Papelería, nombre de una empresa…"))
                    (ui::select("tipo", "Tipo de caso", options!(Kind)).optional().placeholder("Todos").maybe(filters.tipo))
                }
            }))
            @if !saved.is_empty() {
                section {
                    h2 { "Compras guardadas sin analizar" }
                    (ui::items(saved.into_iter().map(|(case, title, at)| {
                        Item::new(super::href(&case, "opportunity"), title)
                            .meta(html! { "Guardada " (time::relative(at, traza_kit::At::now())) })
                    })))
                }
            }
            (list)
        }))
}

/// A closed workspace hides its cases. Saying so avoids looking for them.
pub(super) fn closed(caller: &Caller) -> Page {
    let manages = caller.can("membership:manage");
    Page::new("Casos", Section::Cases).body(ui::empty(
        "Este espacio está cerrado",
        "Los casos siguen guardados, pero nadie puede abrirlos.",
        if manages {
            ui::btn("/lifecycle/cerrar", "Ver cómo abrirlo de nuevo")
        } else {
            html! {}
        },
    ))
}

/// Folders saved from a search of public purchases whose work has not started.
fn unstarted(tx: &traza_db::Tx) -> traza_kit::Result<Vec<(String, String, traza_kit::At)>> {
    tx.all(
        &format!(
            "SELECT c.case_id, c.title, c.updated_at FROM cases_case c
             WHERE c.tenant_id = ? AND c.status <> 'closed' AND {VISIBLE}
               AND EXISTS (SELECT 1 FROM cases_opportunity_evidence e WHERE e.case_id = c.case_id)
               AND NOT EXISTS (SELECT 1 FROM work_revision w WHERE w.case_id = c.case_id)
             ORDER BY c.updated_at DESC LIMIT 10"
        ),
        [tx.tenant()?],
        |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
    )
}

fn entry(work: &Revision, owner: &str) -> Item {
    let content = &work.content;
    let open = content.open_tasks().count() as i64;
    let next = content.open_tasks().filter_map(|task| task.due_date).min();
    let mut item = Item::new(super::href(&work.case_id, ""), work.title.as_str())
        .body(excerpt(&content.scope.question, 180))
        .meta(words::status(work))
        .meta(work.kind.label())
        .meta(owner);
    if open > 0 {
        item = item.meta(fmt::count(open, "tarea abierta", "tareas abiertas"));
    }
    if let Some(day) = next {
        item = item.meta(words::deadline(day));
    }
    let at: Html = html! {
        span.muted title=(time::moment(work.updated_at)) {
            (time::relative(work.updated_at, traza_kit::At::now()))
        }
    };
    item.aside(at)
}
