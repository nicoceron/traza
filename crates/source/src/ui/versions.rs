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

use super::{DATA, Empty, People, areas, day, href};
use crate::{
    adoption::{self, Action, Receipt},
    capability::{self, DIRECTORY, State},
    incident,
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
    people: People,
    /// The directory answers nobody now.
    closed: bool,
    /// People have to choose another version before it can open.
    stuck: bool,
    /// Versions that closed it, because their file is not the one that was stored.
    damaged: BTreeSet<String>,
    /// What people read, whether somebody chose it or not.
    served: Option<Manifest>,
    chosen: Option<(Generation, Receipt)>,
    /// Somebody chose one, and this installation does not have it.
    lost: bool,
    /// The one to go back to, while its file is here.
    previous: Option<Generation>,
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
        let versions = lake.versions(DATASET)?.into_iter().map(|version| version.sha256);
        let kept: BTreeSet<String> = versions.collect();
        let chosen = adoption::in_use(tx, lake)?;
        let previous = listing.head.previous_generation_id.as_ref();
        let previous = previous.map(|id| version::find(tx, id)).transpose()?;
        let deciders = decisions.iter().map(|(receipt, _)| receipt).chain(&last);
        let deciders = deciders.map(|receipt| receipt.actor_id.as_str());
        let preparers = listing.items.iter().map(|item| item.staged_by.as_str());
        Ok(Self {
            people: People::read(tx, deciders.chain(preparers))?,
            closed: capability::serving(tx, DIRECTORY)?.state != State::Active,
            stuck: adoption::stuck(tx, lake)?,
            damaged: incident::damaged_versions(tx, DIRECTORY)?,
            // One that is damaged closes the directory, and this is where it gets solved.
            served: lake.local(DATASET).ok().flatten().map(|table| table.manifest.clone()),
            lost: listing.head.current_generation_id.is_some() && chosen.is_none(),
            chosen: chosen.zip(last),
            previous: previous.filter(|previous| kept.contains(&previous.artifact_sha256)),
            waiting: adoption::waiting(tx, lake)?,
            older: listing.next_before,
            items: listing.items,
            decisions: Slice { items: decisions, next_cursor: told.next_cursor },
            kept,
        })
    }

    /// Whether there is another copy to choose without downloading anything.
    fn another(&self) -> bool {
        let whole = |item: &Generation| {
            self.kept.contains(&item.artifact_sha256) && !self.damaged.contains(&item.generation_id)
        };
        self.waiting.is_some() || self.previous.iter().chain(&self.items).any(whole)
    }
}

async fn list(caller: Caller, Query(past): Query<Past>) -> Out<Page> {
    let lake = caller.get::<Lake>();
    let shelf = caller.read(|tx| Shelf::read(tx, lake, &past))?;
    let mut page = Page::new("Versiones del directorio de empresas", Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .crumb("/source-operations", "Estado de las fuentes")
        .lead(lead(&shelf));
    if shelf.stuck && !shelf.another() {
        page = page.actions(ui::btn(DATA, "Ver cómo se leen los datos"));
    } else if shelf.closed {
        page = page.actions(ui::btn(&href(DIRECTORY), "Ver por qué está cerrado"));
    }
    Ok(page.body(html! {
        (areas())
        @match (&shelf.chosen, &shelf.served) {
            (Some((generation, receipt)), _) => (chosen(&shelf, generation, receipt)),
            (None, Some(manifest)) => (newest(&shelf, manifest)),
            (None, None) => (ui::empty(
                "Esta instalación no tiene descargado el directorio",
                "Cuando lo descargues podrás elegir qué copia leen todos y volver a la anterior si algo sale mal.",
                ui::btn(DATA, "Ver cómo se leen los datos"),
            )),
        }
        @if let Some(download) = &shelf.waiting { (waiting(&shelf, download)) }
        @if !shelf.items.is_empty() { (stored(&shelf)) }
        @if !shelf.decisions.items.is_empty() { (history(&shelf)) }
    }))
}

fn lead(shelf: &Shelf) -> String {
    let chosen = shelf.chosen.as_ref().map(|(generation, _)| time::moment(generation.observed_at));
    if shelf.stuck {
        let next = if shelf.another() {
            "Elige otra y después vuelve a abrirlo."
        } else {
            "No hay otra guardada, así que hay que descargarlo de nuevo, elegir esa copia y volver \
             a abrirlo."
        };
        return format!(
            "El directorio está cerrado porque el archivo de la versión elegida se dañó. {next}"
        );
    }
    if shelf.closed {
        return match chosen {
            Some(copied) => format!(
                "El directorio está cerrado. Cuando alguien lo vuelva a abrir, todos leerán la \
                 copia del {copied}."
            ),
            None => "El directorio está cerrado y nadie ha elegido una versión.".into(),
        };
    }
    match (chosen, &shelf.served) {
        (Some(copied), _) => format!(
            "Todos leen la copia del {copied}. Las descargas nuevas esperan hasta que alguien las \
             compare y decida."
        ),
        (None, Some(_)) => {
            let why = if shelf.lost {
                "La versión elegida ya no está en esta instalación"
            } else {
                "Nadie ha elegido una versión"
            };
            format!("{why}, así que todos leen la descarga más reciente.")
        }
        (None, None) => "Esta instalación no tiene ninguna copia que se pueda leer.".into(),
    }
}

fn chosen(shelf: &Shelf, generation: &Generation, receipt: &Receipt) -> Html {
    let by = shelf.people.of(&receipt.actor_id);
    html! {
        section {
            h2 { (if shelf.closed { "La versión elegida" } else { "La que todos leen" }) }
            (ui::facts([
                ("Descargada", html! { (time::moment(generation.observed_at)) }),
                ("Empresas", html! { (fmt::int(generation.candidate_count as i64)) }),
                ("La eligió", html! { (by) ", el " (time::date(receipt.promoted_at.local_date())) }),
            ]))
            p { (receipt.reason) }
            div.row {
                (ui::small_btn(&at(&generation.generation_id), "Ver esta versión"))
                @if let Some(previous) = &shelf.previous {
                    (ui::link_btn(&at(&previous.generation_id), "Volver a la anterior"))
                }
            }
        }
    }
}

/// Nobody has chosen yet, so people read whatever was downloaded last.
fn newest(shelf: &Shelf, manifest: &Manifest) -> Html {
    html! {
        section {
            h2 { (if shelf.closed { "La descarga más reciente" } else { "La que todos leen" }) }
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

fn waiting(shelf: &Shelf, download: &Version) -> Html {
    let rows = fmt::count(download.manifest.rows as i64, "fila", "filas");
    let button =
        if shelf.stuck { "Revisar esta descarga" } else { "Compararla con la que está en uso" };
    html! {
        section {
            h2 { "Una descarga nueva espera" }
            p { "Se descargó el " (time::moment(download.downloaded_at())) " y tiene " (rows) ". Nadie la lee todavía." }
            (preparing(button))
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
    let is = |one: Option<&Generation>| one.is_some_and(|one| one == item);
    if shelf.damaged.contains(&item.generation_id) {
        ui::mark(Mark::Stop, "Su archivo está dañado")
    } else if is(shelf.chosen.as_ref().map(|(generation, _)| generation)) {
        ui::mark(Mark::Full, if shelf.closed { "Elegida" } else { "En uso" })
    } else if !shelf.kept.contains(&item.artifact_sha256) {
        ui::mark(Mark::Stop, "Su archivo ya no está")
    } else if is(shelf.previous.as_ref()) {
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
