//! How a list changed, and the cases that were compared with it.

use serde::Deserialize;
use traza_kit::{choice, error::explain, fmt, time, unchecked};
use traza_web::{
    Caller, Html, Out, Page, Path, Query, Routes, html, on_paper,
    ui::{self, Item, Mark},
};

use super::{Frame, changed, entries};
use crate::lists::{
    in_cases::{self, UseState},
    model::{Change, Entry, EntryStatus, ImportReceipt, Mode, PrivateList, Version},
    search, store,
};

const CHANGES: i64 = 300;
/// Cases on one page.
const CASES: usize = 50;

pub fn routes() -> Routes {
    Routes::new()
        .page("/lists/{list}/versiones", versions)
        .page("/lists/{list}/versiones/{number}", version)
        .page("/lists/{list}/casos", cases)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Before {
    cursor: Option<i64>,
}

choice! {
    enum Which { Stale = "por-comparar" => "Por volver a comparar" }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Uses {
    ver: Option<Which>,
    pagina: Option<usize>,
}
unchecked!(Before, Uses);

/// What a version did to the entries, in one phrase.
fn summary(version: &Version) -> String {
    let parts = [
        (version.added, "entró", "entraron"),
        (version.updated, "cambió", "cambiaron"),
        (version.removed, "salió", "salieron"),
    ];
    let said = parts.iter().filter(|part| part.0 > 0);
    said.map(|(count, one, many)| {
        format!("{} {}", fmt::int(*count), if *count == 1 { one } else { many })
    })
    .collect::<Vec<_>>()
    .join(", ")
}

async fn versions(
    caller: Caller,
    Path(list): Path<String>,
    Query(query): Query<Before>,
) -> Out<Page> {
    let (frame, page, changes) = caller.read(|tx| {
        let frame = Frame::open(tx, &list)?;
        let page = store::versions(tx, &list, query.cursor, 25)?;
        let changes = store::history(tx, &list, None, 50)?.items;
        Ok((frame, page, changes))
    })?;
    let data: Vec<_> = changes.iter().filter(|card| card.change != Change::Content).collect();
    Ok(frame.page(html! {
        div.split {
            section.stack {
                @if page.items.is_empty() {
                    (ui::empty("Todavía no hay versiones", "La primera se guarda cuando agregas entradas.", html! {}))
                } @else {
                    p.muted { "Cada cambio de las entradas guarda una versión nueva. Los casos dicen con cuál se compararon." }
                    h2.sr { (fmt::count(page.items.len() as i64, "versión", "versiones")) }
                    (ui::items(page.items.iter().map(|version| {
                        let title = format!("Versión {}", version.version);
                        // A copy has the entries of each version among its data, not as a page.
                        let opens = frame.manages || on_paper();
                        let href = if opens { format!("versiones/{}", version.version) } else { String::new() };
                        Item::new(frame.href(&href), title)
                            .body(html! { (version.reason) })
                            .meta(summary(version))
                            .meta(format!("Quedó con {}", entries(version.active_entries)))
                            .meta(version.source.label())
                            .meta(html! { (frame.names.of(&version.created_by)) ", " (time::moment(version.created_at)) })
                    })))
                    (ui::pager(page.next_cursor.as_deref()))
                }
            }
            aside.stack { section { h2 { "Cambios de sus datos" } (history(&frame, &data)) } }
        }
    }))
}

fn history(frame: &Frame, changes: &[&PrivateList]) -> Html {
    let rows: Vec<_> = changes
        .iter()
        .map(|card| {
            let title = html! { (card.change.label()) " por " (frame.names.of(&card.updated_by)) };
            (card.updated_at, title, Some(html! { (card.reason) }))
        })
        .collect();
    ui::history(&rows)
}

async fn version(caller: Caller, Path((list, number)): Path<(String, i64)>) -> Out<Page> {
    caller.require("private_list:manage")?;
    let (frame, version, changes) = caller.read(|tx| {
        let frame = Frame::open(tx, &list)?;
        // Once its time is over, a version only says how much changed.
        let changes =
            if frame.closed() { Vec::new() } else { search::changes(tx, &list, number, CHANGES)? };
        Ok((frame, store::version(tx, &list, number)?, changes))
    })?;
    let whole = html! {
        @if !frame.closed() { (ui::btn(&frame.href(&format!("?version={number}")), "Ver la lista completa")) }
    };
    Ok(frame
        .inner(format!("Versión {number}"))
        .crumb(frame.href("versiones"), "Versiones")
        .lead(html! { (version.reason) })
        .actions(whole)
        .body(html! {
            @if frame.closed() { (frame.standing()) }
            (ui::facts([
                ("Quién", html! { (frame.names.of(&version.created_by)) }),
                ("Cuándo", html! { (time::moment(version.created_at)) }),
                ("De dónde salió", html! { (version.source.label()) }),
                ("Qué cambió", html! { (summary(&version)) }),
                ("Quedó con", html! { (entries(version.active_entries)) }),
            ]))
            @if !frame.closed() { (told(&frame, &version, &changes)) }
            @if let Some(receipt) = &version.import_receipt { (imported(receipt)) }
        }))
}

/// Each entry that a version brought, changed or took out.
fn told(frame: &Frame, version: &Version, changes: &[(Entry, Option<Entry>)]) -> Html {
    let total = version.added + version.updated + version.removed;
    let table = ui::table(["Nombre", "Cambio", "Categoría"]);
    html! {
        section {
            h2 { "Entradas que cambiaron" }
            @if total > CHANGES { p.muted { "Se muestran " (CHANGES) " de " (fmt::int(total)) " cambios." } }
            (table.caption("Entradas que cambiaron en esta versión").rows(changes.iter().map(|(now, before)| {
                let content = now.content.as_ref();
                let said = content.or_else(|| before.as_ref().and_then(|entry| entry.content.as_ref()));
                let (mark, what) = match (now.status, before.as_ref().map(|entry| entry.status)) {
                    (EntryStatus::Removed, _) => (Mark::Stop, "Salió"),
                    (EntryStatus::Active, Some(EntryStatus::Active)) => (Mark::Half, "Cambió"),
                    (EntryStatus::Active, _) => (Mark::Full, "Entró"),
                };
                vec![
                    ui::cell(html! { a href=(frame.href(&format!("entradas/{}", now.entry_id))) {
                        @match said { Some(content) => (content.primary_name), None => "Entrada borrada" }
                    } }),
                    ui::cell(ui::mark(mark, what)),
                    ui::cell(html! { @if let Some(content) = said { (content.category) } }),
                ]
            })))
        }
    }
}

/// What the file brought and what was left out, without repeating what it said.
fn imported(receipt: &ImportReceipt) -> Html {
    html! {
        section {
            h2 { "El archivo" }
            (ui::facts([
                ("Filas con datos", html! { (fmt::int(receipt.rows_total)) }),
                ("Cómo entró", html! { (if receipt.mode == Mode::Replace { "Reemplazó toda la lista" } else { "Se agregó a lo que había" }) }),
                ("Filas que no entraron", html! { (fmt::int(receipt.skipped_total)) }),
            ]))
            @if !receipt.skipped.is_empty() {
                (ui::more("Filas que no entraron y por qué", ui::table(["Fila", "Problema"]).label("Filas que no entraron").rows(receipt.skipped.iter().map(|skipped| vec![
                    ui::cell(html! { (skipped.row) }),
                    ui::cell(html! { @for code in &skipped.codes { div { (explain(code).unwrap_or("No se pudo leer.")) } } }),
                ]))))
            }
        }
    }
}

/// Whether a comparison still holds, as a map symbol and its words.
pub(super) fn holds(state: UseState) -> Html {
    let mark = match state {
        UseState::Current => Mark::Full,
        UseState::Retired | UseState::Expired => Mark::Stop,
        _ => Mark::Due,
    };
    ui::mark(mark, state.label())
}

async fn cases(caller: Caller, Path(list): Path<String>, Query(query): Query<Uses>) -> Out<Page> {
    let stale = query.ver.is_some();
    let page = query.pagina.unwrap_or(1).max(1);
    let (frame, (uses, total)) = caller.read(|tx| {
        let frame = Frame::open(tx, &list)?;
        Ok((frame, in_cases::recent(tx, &list, stale, page, CASES)?))
    })?;
    let pages = usize::try_from(total).unwrap_or(0).div_ceil(CASES);
    let chips = [
        (None, "Todos".to_owned()),
        (Some(Which::Stale.as_str()), Which::Stale.label().to_owned()),
    ];
    let policies = html! {
        @if caller.can("policy:manage") { (ui::btn("/policies", "Ver las políticas")) }
    };
    Ok(frame.page(html! {
        @if uses.is_empty() && !stale {
            (ui::empty(
                "Ningún caso se ha comparado con esta lista",
                "Una política dice con qué listas se compara cada contraparte. Agrega esta lista como fuente en una de sus verificaciones y aplica la política al caso.",
                policies,
            ))
        } @else {
            (ui::chips("ver", query.ver.map(|which| which.as_str()), &chips))
            @if uses.is_empty() {
                (ui::empty("Ninguno está pendiente", "Todas las comparaciones usan la versión de hoy.", html! {}))
            } @else {
                (ui::table(["Caso", "Versión usada", "Comparación", "Exigencia"]).caption("Casos comparados con la lista").rows(uses.iter().map(|item| vec![
                    ui::cell(html! { a href={ "/cases/" (item.case_id) "/verificaciones" } { (item.title) } (changed(item.changed_at)) }),
                    ui::cell(html! { (item.used_version) }),
                    ui::cell(holds(item.state)),
                    (if item.required { "Obligatoria" } else { "Opcional" }).into(),
                ])))
                (ui::pager_for(page, pages))
            }
        }
    }))
}
