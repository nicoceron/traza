//! Which version of the directory of companies everybody reads, and what another one changes.

use std::{collections::BTreeSet, sync::Arc};

use serde::Deserialize;
use traza_db::Tx;
use traza_kit::{At, Digest, Error, Kind, Page as Slice, Result, Str, fmt, time, unchecked};
use traza_net::{
    Lake,
    lake::{Manifest, Version},
};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, redirect, redirect_with,
    ui::{self, Column, Mark, Section},
};

use super::{DATA, Empty, People, areas, day, href, listed, meaning_href};
use crate::{
    adoption::{self, Action, Head, Preview, Promote, Receipt},
    capability::DIRECTORY,
    catalog,
    compare::{self, Comparison, Group, Side},
    version::{self, DATASET, Generation, PROJECTION},
};

const LIST: &str = "/source-operations/versiones";
/// Versions and decisions on one page.
const LISTED: usize = 20;
const TOLD: usize = 10;

pub(super) fn routes() -> Routes {
    let one = format!("{LIST}/{{id}}");
    Routes::new()
        .page(LIST, list)
        .form(&format!("{LIST}/preparar"), prepare)
        .page(&one, page)
        .form(&one, accept)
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

fn at(id: &str) -> String {
    format!("{LIST}/{id}")
}

/// Stores the newest download as a version that can be compared, and shows the comparison.
async fn prepare(caller: Caller, Form(key, _): Form<Empty>) -> Out<Response> {
    let lake = caller.get::<Lake>();
    let generation = caller.write(|tx| version::stage(tx, lake, &key))?;
    Ok(redirect(at(&generation.generation_id)))
}

/// What a person can do with a version.
enum Offer {
    /// Everybody reads it already.
    Using,
    Ready(Box<Preview>),
    /// Something has to happen first.
    Refused(Error),
}

struct View {
    /// Who prepared it.
    by: String,
    generation: Generation,
    offer: Offer,
    /// It is exactly the copy that people read, although nobody chose it.
    same: bool,
    comparison: Option<Comparison>,
}

impl View {
    fn read(tx: &Tx, lake: &Lake, id: &str) -> Result<Self> {
        let generation = version::find(tx, id)?;
        let head = adoption::head(tx)?;
        let back = head.previous_generation_id.as_deref() == Some(id);
        let action = if back { Action::Rollback } else { Action::Promote };
        let using = head.current_generation_id.as_deref() == Some(id);
        let offer = if using {
            Offer::Using
        } else {
            match adoption::preview(tx, lake, id, action) {
                Ok(preview) => Offer::Ready(Box::new(preview)),
                Err(error) if matches!(error.kind(), Kind::Conflict | Kind::Integrity) => {
                    Offer::Refused(error)
                }
                Err(error) => return Err(error),
            }
        };
        let served = lake.served(DATASET)?.map(|(sha256, _)| sha256);
        let same = !using && served.as_ref() == Some(&generation.artifact_sha256);
        // A copy that cannot be opened leaves nothing to compare, and the offer says why.
        let next = version::table(lake, &generation).ok().filter(|_| !using && !same);
        let now = match adoption::current(tx)? {
            Some(current) => version::table(lake, &current).ok().map(Arc::new),
            None => lake.local(DATASET)?,
        };
        let comparison = match (now, next) {
            (Some(now), Some(next)) => Some(compare::compare(&now, &next)?),
            _ => None,
        };
        Ok(Self { by: tx.name_of(&generation.staged_by)?, generation, offer, same, comparison })
    }
}

async fn page(caller: Caller, Path(id): Path<String>) -> Out<Page> {
    let lake = caller.get::<Lake>();
    let view = caller.read(|tx| View::read(tx, lake, &id))?;
    let copied = time::moment(view.generation.observed_at);
    let lead = match &view.offer {
        Offer::Using => "Es la copia que todos leen.",
        _ if view.same => "Es la copia que todos leen hoy, aunque nadie la ha elegido.",
        Offer::Ready(preview) if preview.action == Action::Rollback => {
            "Es la copia que todos leían antes de la actual."
        }
        _ => "Nadie lee esta copia todavía.",
    };
    Ok(Page::new(format!("Directorio de empresas del {copied}"), Section::Settings)
        .crumb("/source-operations", "Estado de las fuentes")
        .crumb(LIST, "Versiones del directorio")
        .lead(lead)
        .body(html! {
            div.split {
                div.stack {
                    @if let Offer::Refused(error) = &view.offer { (refused(error)) }
                    @if let Some(comparison) = &view.comparison { (changes(comparison)) }
                    @if let Offer::Ready(preview) = &view.offer { (decision(preview, view.same)) }
                    @if matches!(view.offer, Offer::Using) {
                        p { "Para cambiarla, elige otra versión de la lista. Las descargas nuevas aparecen allí cuando terminan." }
                        div.row { (ui::btn(LIST, "Ver las otras versiones")) }
                    }
                }
                aside.stack { (about(&view)) }
            }
        }))
}

fn about(view: &View) -> Html {
    let version = &view.generation;
    html! {
        section {
            h2 { "Esta copia" }
            (ui::facts_lines([
                ("Descargada", html! { (time::moment(version.observed_at)) }),
                ("Empresas", html! { (fmt::int(version.candidate_count as i64)) }),
                ("Filas", html! { (fmt::int(version.retained_observations as i64)) }),
                ("Tamaño", html! { (fmt::bytes(version.artifact_bytes)) }),
                ("La preparó", html! { (view.by) ", el " (day(version.staged_at)) }),
            ]))
            (ui::more("Procedencia y huella", ui::facts_lines([
                ("Archivo", html! { code { (version.artifact_sha256) } }),
                ("Registro", html! { code { (version.sha256) } }),
            ])))
        }
    }
}

/// Why a version cannot be chosen yet, and where to solve it.
fn refused(error: &Error) -> Html {
    let (title, link, text) = match error.code() {
        "SOURCE_GENERATION_MEANING_REQUIRED" => (
            "Falta aprobar qué significan sus datos",
            meaning_href(PROJECTION),
            "Leer qué significan y decidir",
        ),
        "SOURCE_GENERATION_BLOCKED" => {
            ("El directorio está cerrado", href(DIRECTORY), "Ver por qué está cerrado")
        }
        _ => ("Esta copia ya no se puede usar", LIST.into(), "Ver las otras versiones"),
    };
    html! {
        section {
            h2 { (title) }
            p { (error.message()) }
            div.row { (ui::btn(&link, text)) }
        }
    }
}

fn changes(comparison: &Comparison) -> Html {
    let (now, next) = (&comparison.now, &comparison.next);
    let row = |name: &'static str, value: &dyn Fn(&Side) -> String| {
        vec![name.into(), value(now).into(), value(next).into()]
    };
    html! {
        section {
            h2 { "Qué cambia" }
            p { (moved(comparison)) }
            (group("Empresas que llegan", &comparison.arriving))
            (group("Empresas que salen", &comparison.leaving))
            (group("Empresas que cambian de nombre", &comparison.renamed))
            (columns(comparison))
            (ui::table(["Dato", "La que está en uso", "Esta copia"]).caption("Las dos copias").rows([
                row("Empresas", &|side| fmt::int(side.companies as i64)),
                row("Filas", &|side| fmt::int(side.rows as i64)),
                row("Años que cubre", &|side| match side.years {
                    Some((from, to)) if from == to => from.to_string(),
                    Some((from, to)) => format!("De {from} a {to}"),
                    None => "Ninguno".into(),
                }),
                row("Descargada", &|side| time::moment(side.downloaded_at)),
                row("La fuente la actualizó", &|side| side.updated_at.map_or_else(|| "No lo dice".into(), time::moment)),
                row("Contenido", &|side| if side.sample { "Inventado, de ejemplo" } else { "Publicado" }.into()),
            ]))
        }
    }
}

/// `12 empresas llegan, 3 salen y 1 cambia de nombre.`
fn moved(comparison: &Comparison) -> String {
    if comparison.same_companies() {
        return "Las dos copias tienen las mismas empresas con los mismos nombres.".into();
    }
    let mut parts: Vec<String> = Vec::new();
    for (group, one, many) in [
        (&comparison.arriving, "llega", "llegan"),
        (&comparison.leaving, "sale", "salen"),
        (&comparison.renamed, "cambia de nombre", "cambian de nombre"),
    ] {
        if group.count > 0 {
            // The first part says what is counted.
            let noun = if parts.is_empty() { ["empresa ", "empresas "] } else { [""; 2] };
            let (one, many) = (format!("{}{one}", noun[0]), format!("{}{many}", noun[1]));
            parts.push(fmt::count(group.count as i64, &one, &many));
        }
    }
    format!("{}.", listed(&parts))
}

/// The companies of a group. A long list waits closed.
fn group(title: &str, group: &Group) -> Html {
    let list = html! {
        ul {
            @for company in &group.named {
                li {
                    (company.name) ", NIT " (company.nit)
                    @if let Some(before) = &company.before { ". Antes se llamaba " (before) }
                }
            }
        }
        @if group.count > group.named.len() {
            p.muted { "Aquí ves las primeras " (group.named.len()) " de " (fmt::int(group.count as i64)) "." }
        }
    };
    match group.count {
        0 => html! {},
        1..=5 => html! { h3 { (title) } (list) },
        _ => ui::more(title, list),
    }
}

fn columns(comparison: &Comparison) -> Html {
    html! {
        @if !comparison.new_columns.is_empty() {
            p { "Trae además " (listed(&comparison.new_columns)) ". Traza no usa esas columnas." }
        }
        @if !comparison.lost_columns.is_empty() {
            p { "Ya no trae " (listed(&comparison.lost_columns)) ". Traza puede responder sin esas columnas." }
        }
        @if !comparison.retyped.is_empty() {
            p { "Cambió el tipo de " (listed(&comparison.retyped)) "." }
        }
    }
}

fn decision(preview: &Preview, same: bool) -> Html {
    let surfaces = catalog::find(DIRECTORY).map(|binding| binding.surfaces).unwrap_or_default();
    let head = &preview.head;
    let button = match preview.action {
        Action::Promote => "Usar esta copia para todos",
        Action::Rollback => "Volver a esta copia para todos",
    };
    html! {
        section {
            h2 { "Qué va a pasar" }
            ul {
                @if same { li { "Nada cambia hoy, porque es la misma copia que ya se lee." } }
                @else { li { "Desde la próxima consulta todos leen esta copia en " (listed(surfaces)) "." } }
                li { "Las descargas nuevas esperan hasta que alguien las compare y decida." }
                li { "Los casos conservan la evidencia como se guardó." }
                @if head.current_generation_id.is_some() { li { "Se puede volver a la copia que se lee hoy." } }
            }
        }
        section {
            h2 { "Tu decisión" }
            (ui::form(&at(&preview.generation.generation_id), html! {
                (ui::hidden("huella", &preview.generation.sha256))
                (ui::hidden("version", head.version))
                @if let Some(current) = &head.current_generation_id { (ui::hidden("actual", current)) }
                (ui::hidden("accion", preview.action))
                (ui::hidden("vista", &preview.sha256))
                (ui::textarea("motivo", "Por qué").max(2000).hint("Al menos diez caracteres. Queda en la historia con tu nombre."))
                div.row {
                    button.btn.main type="submit" { (button) }
                    (ui::link_btn(LIST, "Volver sin cambiar nada"))
                }
            }))
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Chosen {
    huella: Digest,
    version: i64,
    /// The version that was in use on screen.
    actual: Option<Str<75, 75>>,
    accion: Action,
    vista: Digest,
    motivo: Str<10, 2000>,
}
unchecked!(Chosen);

async fn accept(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Chosen>,
) -> Out<Response> {
    let lake = caller.get::<Lake>();
    let copied = caller.write(|tx| {
        let generation = version::find(tx, &id)?;
        let body = Promote {
            generation_id: Str::clip(&generation.generation_id),
            generation_sha256: form.huella,
            expected_version: form.version,
            expected_current_generation_id: form.actual,
            action: form.accion,
            preview_sha256: form.vista,
            reason: form.motivo,
        };
        adoption::promote(tx, lake, &body, &key)?;
        Ok(generation.observed_at)
    })?;
    let message = format!("Todos leen ahora la copia del {}", time::moment(copied));
    Ok(redirect_with(LIST, &message))
}
