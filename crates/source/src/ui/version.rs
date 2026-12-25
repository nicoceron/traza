//! One version of the directory of companies: what it changes and the decision to use it.

use std::sync::Arc;

use serde::Deserialize;
use traza_db::Tx;
use traza_kit::{Digest, Error, Kind, Result, Str, fmt, text::together, time, unchecked};
use traza_net::Lake;
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, redirect_with,
    ui::{self, Section},
};

use super::{
    day, href, meaning_href,
    versions::{LIST, at},
};
use crate::{
    adoption::{self, Action, Preview, Promote},
    capability::{self, DIRECTORY, State},
    catalog,
    compare::{self, Comparison, Group, Side},
    incident,
    version::{self, DATASET, Generation, PROJECTION},
};

pub(super) fn routes() -> Routes {
    let one = at("{id}");
    Routes::new().page(&one, page).form(&one, accept)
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
    /// Its file closed the directory because it is not the one that was stored.
    damaged: bool,
    /// The directory answers nobody now.
    closed: bool,
    /// It is exactly the copy that people read, although nobody chose it.
    same: bool,
    /// Somebody chose the copy that people read now, so they can go back to it.
    chosen: bool,
    comparison: Option<Comparison>,
}

impl View {
    fn read(tx: &Tx, lake: &Lake, id: &str) -> Result<Self> {
        let generation = version::find(tx, id)?;
        let head = adoption::head(tx)?;
        let back = head.previous_generation_id.as_deref() == Some(id);
        let action = if back { Action::Rollback } else { Action::Promote };
        let current = adoption::in_use(tx, lake)?;
        let using = current.as_ref().is_some_and(|current| current.generation_id == id);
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
        let now = match &current {
            Some(current) => version::table(lake, current).ok().map(Arc::new),
            None => lake.local(DATASET).ok().flatten(),
        };
        let comparison = match (now, next) {
            (Some(now), Some(next)) => Some(compare::compare(&now, &next)?),
            _ => None,
        };
        Ok(Self {
            by: tx.name_of(&generation.staged_by)?,
            damaged: incident::damaged_versions(tx, DIRECTORY)?.contains(id),
            closed: capability::serving(tx, DIRECTORY)?.state != State::Active,
            chosen: current.is_some(),
            generation,
            offer,
            same,
            comparison,
        })
    }
}

async fn page(caller: Caller, Path(id): Path<String>) -> Out<Page> {
    let lake = caller.get::<Lake>();
    let view = caller.read(|tx| View::read(tx, lake, &id))?;
    let copied = time::moment(view.generation.observed_at);
    let lead = match &view.offer {
        _ if view.damaged => "Su archivo se dañó, así que nadie puede leer esta copia.",
        Offer::Using if view.closed => "Es la versión elegida, pero el directorio está cerrado.",
        Offer::Using => "Es la copia que todos leen.",
        _ if view.closed => "El directorio está cerrado, así que nadie lee esta copia.",
        _ if view.same => "Es la copia que todos leen hoy, aunque nadie la ha elegido.",
        Offer::Ready(preview) if preview.action == Action::Rollback => {
            "Es la copia que todos leían antes de la actual."
        }
        _ => "Nadie lee esta copia.",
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
                    @if let Offer::Ready(preview) = &view.offer { (decision(preview, &view)) }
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
    format!("{}.", together(&parts, "y"))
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
            p { "Trae además " (together(&comparison.new_columns, "y")) ". Traza no usa esas columnas." }
        }
        @if !comparison.lost_columns.is_empty() {
            p { "Ya no trae " (together(&comparison.lost_columns, "y")) ". Traza puede responder sin esas columnas." }
        }
        @if !comparison.retyped.is_empty() {
            p { "Cambió el tipo de " (together(&comparison.retyped, "y")) "." }
        }
    }
}

fn decision(preview: &Preview, view: &View) -> Html {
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
                @if view.closed { li { "El directorio sigue cerrado hasta que alguien lo vuelva a abrir. Desde ese momento todos leen esta copia en " (together(surfaces, "y")) "." } }
                @else if view.same { li { "Nada cambia hoy, porque es la misma copia que ya se lee." } }
                @else { li { "Desde la próxima consulta todos leen esta copia en " (together(surfaces, "y")) "." } }
                li { "Las descargas nuevas esperan hasta que alguien las compare y decida." }
                li { "Los casos conservan la evidencia como se guardó." }
                @if view.chosen && !view.closed { li { "Se puede volver a la copia que se lee hoy." } }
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
    let (copied, closed) = caller.write(|tx| {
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
        let closed = capability::serving(tx, DIRECTORY)?.state != State::Active;
        Ok((time::moment(generation.observed_at), closed))
    })?;
    if closed {
        let message = format!("Elegiste la copia del {copied}. Falta volver a abrir el directorio");
        return Ok(redirect_with(format!("{}/abrir", href(DIRECTORY)), &message));
    }
    Ok(redirect_with(LIST, format!("Todos leen ahora la copia del {copied}")))
}
