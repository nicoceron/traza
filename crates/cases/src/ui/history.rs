//! Every version of a case, and any of them as it was.

use serde::Deserialize;
use traza_kit::{time, unchecked};
use traza_web::{
    Caller, Html, Out, Page, Path, Query, Routes, html,
    ui::{self, Section},
};

use super::{Sheet, href, words};
use crate::{
    Cases,
    work::{HistoryItem, OwnerChange},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/cases/{case}/historial", history)
        .page("/cases/{case}/historial/{revision}", version)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Paged {
    cursor: Option<String>,
}
unchecked!(Paged);

async fn history(
    caller: Caller,
    Path(case): Path<String>,
    Query(paged): Query<Paged>,
) -> Out<Page> {
    let (sheet, page) = caller.read(|tx| {
        let cases = caller.get::<Cases>();
        Ok((Sheet::open(tx, &case, cases)?, cases.history(tx, &case, paged.cursor.as_deref(), 20)?))
    })?;
    let entries: Vec<_> = page
        .items
        .iter()
        .map(|item| (item.summary.updated_at, headline(&sheet, item), detail(&sheet, item)))
        .collect();
    Ok(sheet.page(html! {
        section.narrow {
            h2 { "Lo que ha pasado" }
            p.muted { "Traza guarda cada versión completa. Ninguna se puede editar ni borrar por separado." }
            (ui::history(&entries))
            (ui::pager(page.next_cursor.as_deref()))
        }
    }))
}

fn headline(sheet: &Sheet, item: &HistoryItem) -> Html {
    let summary = &item.summary;
    html! {
        a href=(sheet.href(&format!("historial/{}", summary.revision))) { "Versión " (summary.revision) }
        " de " (sheet.names.of(&summary.updated_by))
    }
}

fn detail(sheet: &Sheet, item: &HistoryItem) -> Option<Html> {
    let reason = item.reopened_reason.as_deref().map(words::reopened);
    if reason.is_none() && item.owner_changes.is_empty() {
        return None;
    }
    let moved = |change: &OwnerChange| {
        let what = if change.scope == "case" { "El caso" } else { "Una tarea" };
        let (before, after) = (sheet.names.of(&change.before), sheet.names.of(&change.after));
        format!("{what} pasó de {before} a {after}")
    };
    Some(html! {
        @if let Some(reason) = reason { div { (reason) ". La decisión volvió a quedar pendiente." } }
        @for change in &item.owner_changes { div { (moved(change)) } }
    })
}

async fn version(caller: Caller, Path((case, revision)): Path<(String, i64)>) -> Out<Page> {
    let (work, names) = caller
        .read(|tx| Ok((caller.get::<Cases>().get(tx, &case, Some(revision))?, tx.names()?)))?;
    let content = &work.content;
    Ok(Page::new(format!("{}, versión {revision}", work.title), Section::Cases)
        .crumb("/cases", "Casos")
        .crumb(href(&case, ""), work.title.as_str())
        .crumb(href(&case, "historial"), "Historial")
        .lead(html! { "Así estaba el caso el " (time::moment(work.updated_at)) ", cuando lo guardó " (names.of(&work.updated_by)) "." })
        .body(html! {
            (ui::facts([
                ("Estado", words::status(&work)),
                ("Responsable", html! { (names.of(&content.owner)) }),
                ("Decisión", words::disposition(content.decision.disposition)),
                ("Corte", html! { (time::date(content.scope.as_of)) }),
            ]))
            section { h2 { "Pregunta" } p { (content.scope.question) } }
            @if !content.decision.rationale.is_empty() {
                section { h2 { "Razón de la decisión" } p { (content.decision.rationale) } }
            }
            @if !content.checks.is_empty() {
                section { h2 { "Verificaciones" }
                    (ui::table(["Verificación", "Resultado", "Revisión"]).rows(content.checks.iter().map(|check| {
                        vec![check.label.as_str().into(), words::support(check).into(), words::review(check.review).into()]
                    }))) }
            }
            @if !content.tasks.is_empty() {
                section { h2 { "Tareas" }
                    (ui::table(["Tarea", "Responsable", "Estado"]).rows(content.tasks.iter().map(|task| {
                        vec![task.title.as_str().into(), names.of(&task.owner).into(), task.status.label().into()]
                    }))) }
            }
            section { h2 { "Evidencia" }
                (ui::table(["Evidencia", "Tipo", "Leída"]).rows(work.evidence.iter().map(|item| {
                    vec![item.title().into(), item.kind.label().into(), time::moment(item.observed_at).into()]
                }))) }
            (ui::more("Huella de esta versión", html! {
                (ui::facts_lines([
                    ("SHA-256", html! { code { (work.sha256) } }),
                    ("Versión anterior", html! { @match &work.previous_sha256 { Some(sha) => code { (sha) }, None => "Es la primera" } }),
                ]))
            }))
        }))
}
