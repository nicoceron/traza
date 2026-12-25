//! Which version of the directory of companies everybody reads, and the ones that wait.

use std::collections::BTreeSet;

use serde::Deserialize;
use traza_db::Tx;
use traza_kit::{At, Page as Slice, Result, Str, fmt, time, unchecked};
use traza_net::{
    Lake,
    lake::{Manifest, Version},
};
use traza_web::{
    Caller, Form, Html, Out, Page, Query, Response, Routes, html, redirect,
    ui::{self, Column, Mark, Section},
};

use super::{DATA, Empty, People, areas, day};
use crate::{
    adoption::{self, Action, Head, Receipt},
    version::{self, DATASET, Generation},
};

pub(super) const LIST: &str = "/source-operations/versiones";
/// Versions and decisions on one page.
const LISTED: usize = 20;
const TOLD: usize = 10;

pub(super) fn routes() -> Routes {
    Routes::new().page(LIST, list).form(&format!("{LIST}/preparar"), prepare)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Past {
    /// Continue the list after this version.
    antes: Option<Str<75, 75>>,
    /// Continue the history before this decision.
    hasta: Option<i64>,
}
unchecked!(Past);

struct Shelf {
    head: Head,
    people: People,
    /// What people read, whether somebody chose it or not.
    served: Option<Manifest>,
    chosen: Option<(Generation, Receipt)>,
    waiting: Option<Version>,
    items: Vec<Generation>,
    older: Option<String>,
    /// Decisions with the day of the copy that each one chose.
    decisions: Slice<(Receipt, At)>,
    /// Files that are still stored.
    kept: BTreeSet<String>,
}

impl Shelf {
    fn read(tx: &Tx, lake: &Lake, past: &Past) -> Result<Self> {
        let listing = version::list(tx, past.antes.as_ref().map(|id| id.as_str()), LISTED)?;
        let told = adoption::decisions(tx, past.hasta, TOLD)?;
        let days = told.items.iter().map(|receipt| {
            Ok((receipt.clone(), version::find(tx, &receipt.generation_id)?.observed_at))
        });
        let decisions: Vec<(Receipt, At)> = days.collect::<Result<_>>()?;
        let last = adoption::decisions(tx, None, 1)?.items.pop();
        let deciders = decisions.iter().map(|(receipt, _)| receipt).chain(&last);
        let deciders = deciders.map(|receipt| receipt.actor_id.as_str());
        let preparers = listing.items.iter().map(|item| item.staged_by.as_str());
        Ok(Self {
            people: People::read(tx, deciders.chain(preparers))?,
            served: lake.local(DATASET)?.map(|table| table.manifest.clone()),
            chosen: adoption::current(tx)?.zip(last),
            waiting: adoption::waiting(tx, lake)?,
            older: listing.next_before,
            items: listing.items,
            head: listing.head,
            decisions: Slice { items: decisions, next_cursor: told.next_cursor },
            kept: lake.versions(DATASET)?.into_iter().map(|version| version.sha256).collect(),
        })
    }
}

async fn list(caller: Caller, Query(past): Query<Past>) -> Out<Page> {
    let lake = caller.get::<Lake>();
    let shelf = caller.read(|tx| Shelf::read(tx, lake, &past))?;
    let page = Page::new("Versiones del directorio de empresas", Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .crumb("/source-operations", "Estado de las fuentes")
        .lead(lead(&shelf));
    Ok(page.body(html! {
        (areas())
        @match (&shelf.chosen, &shelf.served) {
            (Some((generation, receipt)), _) => (chosen(&shelf, generation, receipt)),
            (None, Some(manifest)) => (newest(manifest)),
            (None, None) => (ui::empty(
                "Esta instalación no tiene descargado el directorio",
                "Cuando lo descargues podrás elegir qué copia leen todos y volver a la anterior si algo sale mal.",
                ui::btn(DATA, "Ver cómo se leen los datos"),
            )),
        }
        @if let Some(download) = &shelf.waiting { (waiting(download)) }
        @if !shelf.items.is_empty() { (stored(&shelf)) }
        @if !shelf.decisions.items.is_empty() { (history(&shelf)) }
    }))
}

fn lead(shelf: &Shelf) -> String {
    match (&shelf.chosen, &shelf.served) {
        (Some((generation, _)), _) => format!(
            "Todos leen la copia del {}. Las descargas nuevas esperan hasta que alguien las \
             compare y decida.",
            time::moment(generation.observed_at)
        ),
        (None, Some(_)) => {
            "Nadie ha elegido una versión, así que todos leen la descarga más reciente.".into()
        }
        (None, None) => "Todavía no hay ninguna copia para leer.".into(),
    }
}

fn chosen(shelf: &Shelf, generation: &Generation, receipt: &Receipt) -> Html {
    let by = shelf.people.of(&receipt.actor_id);
    html! {
        section {
            h2 { "La que todos leen" }
            (ui::facts([
                ("Descargada", html! { (time::moment(generation.observed_at)) }),
                ("Empresas", html! { (fmt::int(generation.candidate_count as i64)) }),
                ("La eligió", html! { (by) ", el " (time::date(receipt.promoted_at.local_date())) }),
            ]))
            p { (receipt.reason) }
            div.row {
                (ui::small_btn(&at(&generation.generation_id), "Ver esta versión"))
                @if let Some(previous) = &shelf.head.previous_generation_id {
                    (ui::link_btn(&at(previous), "Volver a la anterior"))
                }
            }
        }
    }
}

/// Nobody has chosen yet, so people read whatever was downloaded last.
fn newest(manifest: &Manifest) -> Html {
    html! {
        section {
            h2 { "La que todos leen" }
            (ui::facts([
                ("Descargada", html! { (time::moment(manifest.finished_at.unwrap_or(manifest.started_at))) }),
                ("Filas", html! { (fmt::int(manifest.rows as i64)) }),
                ("Contenido", html! { @if manifest.sample { "Inventado, de ejemplo" } @else { "Publicado por Supersociedades" } }),
            ]))
            p { "Cada descarga nueva la reemplaza. Si la eliges, todos se quedan en ella y las descargas nuevas esperan hasta que alguien las compare y decida." }
            (preparing("Revisar esta descarga"))
        }
    }
}

fn waiting(download: &Version) -> Html {
    let rows = fmt::count(download.manifest.rows as i64, "fila", "filas");
    html! {
        section {
            h2 { "Una descarga nueva espera" }
            p { "Se descargó el " (time::moment(download.downloaded_at())) " y tiene " (rows) ". Nadie la lee todavía." }
            (preparing("Compararla con la que está en uso"))
        }
    }
}

fn preparing(button: &str) -> Html {
    ui::form(&format!("{LIST}/preparar"), ui::submit(button))
}

fn stored(shelf: &Shelf) -> Html {
    let columns = [
        Column::new("Descargada"),
        Column::num("Empresas"),
        Column::new("La preparó"),
        Column::new("Estado"),
    ];
    let rows = shelf.items.iter().map(|item| {
        vec![
            ui::cell(
                html! { a href=(at(&item.generation_id)) { (time::moment(item.observed_at)) } },
            ),
            ui::cell(fmt::int(item.candidate_count as i64)),
            ui::cell(html! { (shelf.people.of(&item.staged_by)) small { (day(item.staged_at)) } }),
            ui::cell(state(shelf, item)),
        ]
    });
    html! {
        section {
            h2 { "Versiones preparadas" }
            (ui::table(columns).caption("La más reciente primero").rows(rows))
            @if let Some(older) = &shelf.older {
                div.row { (ui::small_btn(&format!("{LIST}?antes={older}"), "Ver versiones anteriores")) }
            }
        }
    }
}

fn state(shelf: &Shelf, item: &Generation) -> Html {
    let is = |id: &Option<String>| id.as_ref() == Some(&item.generation_id);
    if is(&shelf.head.current_generation_id) {
        ui::mark(Mark::Full, "En uso")
    } else if !shelf.kept.contains(&item.artifact_sha256) {
        ui::mark(Mark::Stop, "Su archivo ya no está")
    } else if is(&shelf.head.previous_generation_id) {
        ui::mark(Mark::Half, "La anterior")
    } else {
        ui::mark(Mark::Open, "Sin usar")
    }
}

fn history(shelf: &Shelf) -> Html {
    let entries: Vec<_> = shelf
        .decisions
        .items
        .iter()
        .map(|(receipt, copied)| {
            let verb = match receipt.action {
                Action::Promote => "eligió",
                Action::Rollback => "volvió a",
            };
            let copy = time::moment(*copied);
            let name = shelf.people.of(&receipt.actor_id);
            (
                receipt.promoted_at,
                html! { (name) " " (verb) " la copia del " (copy) },
                Some(html! { (receipt.reason) }),
            )
        })
        .collect();
    html! {
        section {
            h2 { "Historia" }
            (ui::history(&entries))
            @if let Some(older) = &shelf.decisions.next_cursor {
                div.row { (ui::small_btn(&format!("{LIST}?hasta={older}"), "Ver decisiones anteriores")) }
            }
        }
    }
}

/// Address of one version.
pub(super) fn at(id: &str) -> String {
    format!("{LIST}/{id}")
}

/// Stores the newest download as a version that can be compared, and shows the comparison.
async fn prepare(caller: Caller, Form(key, _): Form<Empty>) -> Out<Response> {
    let lake = caller.get::<Lake>();
    let generation = caller.write(|tx| version::stage(tx, lake, &key))?;
    Ok(redirect(at(&generation.generation_id)))
}
