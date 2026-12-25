//! The first page of help: whether Traza works, what failed and what was asked.

use serde::Deserialize;
use traza_db::Tx;
use traza_kit::{Kind, Page as Slice, Result, fmt, time, unchecked};
use traza_source::catalog;
use traza_web::{
    Caller, Fault, Html, Out, Page, Query, Routes, html,
    ui::{self, Item, Section},
};

use super::{address, called, day, failures, ideas, own, words};
use crate::{
    acting::Acting,
    failure, feedback,
    seen::{self, Answer},
    status::{self, Component, Health, Status},
    suggestion,
    suggestion::title,
    support::{self, Request, Stage},
};

/// Entries of each list on the first page. The complete lists have their own.
const FEW: usize = 5;
const MANY: usize = 25;

pub(super) fn routes() -> Routes {
    Routes::new().page("/support", help).page("/support/solicitudes", requests)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    /// The page that the person was looking at.
    desde: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Listed {
    etapa: Option<Stage>,
    cursor: Option<String>,
}
unchecked!(Asked, Listed);

/// A request with what its list says about whoever wrote it.
struct Row {
    request: Request,
    /// Only for whoever answers.
    from: Option<String>,
}

struct View {
    /// What others wrote to this person and still waits for them.
    answers: Vec<Answer>,
    status: Status,
    failed: Slice<failures::Row>,
    mine: Slice<Request>,
    /// What everybody is waiting for, and how many there are.
    queue: Option<(Vec<Row>, i64)>,
    /// Suggestions that wait for this person.
    ideas: i64,
    /// Reports about evidence that wait for this person.
    reports: i64,
}

async fn help(caller: std::result::Result<Caller, Fault>, Query(asked): Query<Asked>) -> Out<Page> {
    let caller = match caller {
        Ok(caller) => caller,
        Err(Fault(error)) if error.kind() == Kind::Unauthorized => return Ok(visitor()),
        Err(fault) => return Err(fault),
    };
    let view = caller.read(|tx| view(tx, &caller))?;
    let case = asked.desde.as_deref().and_then(case_of);
    let new = address("/support/nueva", &[("caso", case)]);
    let label = if case.is_some() { "Pedir ayuda con este caso" } else { "Pedir ayuda" };
    Ok(Page::new("Ayuda", Section::None)
        .lead(lead(&view.status))
        .actions(ui::main_btn(&new, label))
        .body(html! {
            (answers(&view.answers))
            div.split {
                div.stack {
                    @if let Some((first, total)) = &view.queue { (pending(first, *total)) }
                    (state(&view.status))
                    (failed(&view))
                }
                aside.stack {
                    (mine(&view))
                    (reports(&view))
                    (ideas(&view))
                }
            }
        }))
}

fn view(tx: &Tx, caller: &Caller) -> Result<View> {
    let by = Acting::own(tx)?;
    let failed = failure::list(&by, None, FEW)?;
    let queue = if by.answers {
        let first = support::queue(tx, Stage::Pending, None, FEW)?.items;
        Some((rows(tx, first)?, support::queued(tx, Stage::Pending)?))
    } else {
        None
    };
    let reviews = tx.can("quality:review") && tx.can("case:read");
    Ok(View {
        answers: seen::answers(tx)?,
        status: status::status(tx, &caller.app)?,
        failed: Slice {
            items: failures::rows(&by, failed.items)?,
            next_cursor: failed.next_cursor,
        },
        mine: support::mine(&by, None, FEW)?,
        queue,
        ideas: if by.answers { suggestion::queued(tx, suggestion::Stage::Pending)? } else { 0 },
        reports: if reviews { feedback::unsettled(tx)? } else { 0 },
    })
}

/// The case of an address such as `/cases/{case}/tareas`.
fn case_of(path: &str) -> Option<&str> {
    let mut words = path.strip_prefix("/cases/")?.split(['/', '?', '#']);
    words.next().filter(|case| !case.is_empty() && *case != "nuevo")
}

/// Someone whose session ended, or who never had one.
fn visitor() -> Page {
    Page::new("Ayuda", Section::None)
        .lead("Entra para pedir ayuda. Así la respuesta queda junto a lo que falló.")
        .actions(ui::main_btn("/entrar?volver=/support", "Entrar"))
        .body(html! {
            section {
                h2 { "Si no puedes entrar" }
                p {
                    "Escribe al correo que aparece en los "
                    a href="/terminos" { "términos del servicio" }
                    ". Di con qué correo entrabas y en qué organización."
                }
            }
        })
}

fn lead(status: &Status) -> String {
    let sources = |health| status.with(health).filter(|part| source(part)).count() as i64;
    let (silent, absent) = (sources(Health::Down), sources(Health::Off));
    if silent > 0 {
        let silent = fmt::count(silent, "fuente no responde", "fuentes no responden");
        return format!("Traza funciona, pero {silent}.");
    }
    if absent > 0 {
        let absent = fmt::count(absent, "fuente no tiene", "fuentes no tienen");
        return format!("Traza funciona. {absent} datos en esta instalación.");
    }
    if sources(Health::Limited) > 0 {
        return "Traza funciona, y responde con datos de ejemplo.".into();
    }
    "Traza y todas sus fuentes funcionan.".into()
}

/// Answers that this person has to reply to or has not read. They are the first thing to know.
fn answers(found: &[Answer]) -> Html {
    let links = |owed: bool| {
        let chosen: Vec<_> = found.iter().filter(|answer| answer.owed == owed).collect();
        let list = html! {
            ul {
                @for answer in &chosen {
                    @if answer.idea { li { a href=(ideas::href(&answer.subject)) { (title(&answer.about)) } } }
                    @else { li { a href=(href(&answer.subject)) { (answer.about) } } }
                }
            }
        };
        (chosen.len() as i64, list)
    };
    let ((owed, waiting), (unread, news)) = (links(true), links(false));
    html! {
        @if owed > 0 { section { h2 { "Te respondieron y falta un dato tuyo" } (waiting) } }
        @if unread > 0 {
            section {
                h2 { "Tienes " (fmt::count(unread, "respuesta sin leer", "respuestas sin leer")) }
                (news)
            }
        }
    }
}

/// Address of a request.
pub(crate) fn href(id: &str) -> String {
    format!("/support/solicitudes/{id}")
}

fn rows(tx: &Tx, requests: Vec<Request>) -> Result<Vec<Row>> {
    let row = |request: Request| {
        let name = called(tx, &request.submitted_by)?;
        let from = if own(tx, &request.tenant_id)? {
            name
        } else {
            format!("{name}, de otro espacio de trabajo")
        };
        Ok(Row { request, from: Some(from) })
    };
    requests.into_iter().map(row).collect()
}

fn listed(rows: &[Row]) -> Html {
    ui::items(rows.iter().map(|Row { request, from }| {
        let mut item = Item::new(href(&request.request_id), request.submission.summary.as_str())
            .meta(words::request(request.status));
        if let Some(from) = from {
            item = item.meta(html! { (from) });
        }
        item.meta(html! { (day(request.updated_at)) })
    }))
}

fn pending(first: &[Row], total: i64) -> Html {
    html! {
        section {
            h2 { "Por responder" }
            @if first.is_empty() { p { "Nadie espera una respuesta." } }
            @else {
                (listed(first))
                @if total > first.len() as i64 { p.muted { "Son " (total) ". Aquí ves las que más han esperado." } }
            }
            div.row { (ui::small_btn("/support/solicitudes", "Ver todas las solicitudes")) }
        }
    }
}

fn state(status: &Status) -> Html {
    let silent: Vec<_> = status.with(Health::Down).collect();
    html! {
        section {
            h2 { "Cómo está Traza ahora" }
            @if silent.is_empty() { p { "Ninguna fuente está en pausa ni tiene una copia dañada." } }
            @else { (ui::items(silent.iter().map(|part| stopped(part)))) }
            (ui::more("Ver cada parte de Traza", parts(status)))
        }
    }
}

/// Every part with how it is, and only the names of the sources that have nothing to answer with.
fn parts(status: &Status) -> Html {
    let absent = |part: &&Component| part.status == Health::Off && source(part);
    let (absent, present): (Vec<_>, Vec<_>) = status.components.iter().partition(absent);
    let rows = present.into_iter().map(|part| {
        vec![
            ui::cell(part.label),
            ui::cell(words::health(part.status)),
            ui::cell(&part.explanation),
        ]
    });
    let table = ui::table(["Parte", "Estado", "Detalle"])
        .caption(format!("Comprobado el {}", time::moment(status.checked_at)))
        .rows(rows);
    html! {
        div.stack {
            (table)
            @if !absent.is_empty() {
                section {
                    h3 { "Sin datos en esta instalación" }
                    ul { @for part in absent { li { (part.label) } } }
                }
            }
        }
    }
}

/// Whether a part is a source and not something of Traza itself.
fn source(part: &Component) -> bool {
    catalog::find(&part.key).is_some()
}

fn stopped(part: &Component) -> Item {
    let item = Item::new(format!("/support/afectado/{}", part.key), part.label)
        .body(&part.explanation)
        .meta(words::health(part.status));
    match part.since {
        Some(since) => item.meta(html! { "Desde el " (day(since)) }),
        None => item,
    }
}

fn failed(view: &View) -> Html {
    let failed = &view.failed;
    html! {
        section {
            h2 { "Lo que falló" }
            @if failed.items.is_empty() {
                p {
                    @if view.queue.is_some() { "En este espacio de trabajo no hay fallas guardadas." }
                    @else { "No tienes fallas guardadas." }
                    " Si algo no te funciona, pide ayuda y cuéntalo."
                }
            } @else {
                (failures::table(&failed.items))
                @if failed.next_cursor.is_some() { div.row { (ui::small_btn("/support/fallas", "Ver todo lo que falló")) } }
            }
        }
    }
}

fn mine(view: &View) -> Html {
    let asked = &view.mine.items;
    html! {
        @if view.queue.is_none() || !asked.is_empty() {
            section {
                h2 { "Mis solicitudes" }
                @if asked.is_empty() { p.muted { "Todavía no has pedido ayuda. Lo que pidas y sus respuestas quedan aquí." } }
                @else {
                    ul.stack.tight {
                        @for request in asked {
                            li {
                                a href=(href(&request.request_id)) { (request.submission.summary) }
                                div { (words::request(request.status)) }
                            }
                        }
                    }
                    @if view.mine.next_cursor.is_some() { p { a href="/support/solicitudes" { "Ver todas" } } }
                }
            }
        }
    }
}

/// Whoever reviews data learns here that somebody waits for them.
fn reports(view: &View) -> Html {
    html! {
        @if view.reports > 0 {
            section {
                h2 { "Problemas con evidencia" }
                p { (fmt::count(view.reports, "espera una revisión", "esperan una revisión")) "." }
                p { a href="/sugerencias#problemas" { "Ver los problemas reportados" } }
            }
        }
    }
}

fn ideas(view: &View) -> Html {
    html! {
        section {
            h2 { "Sugerencias" }
            @if view.queue.is_some() {
                p {
                    @if view.ideas == 0 { "Ninguna espera una decisión." }
                    @else { (fmt::count(view.ideas, "espera una decisión", "esperan una decisión")) "." }
                }
                p { a href="/sugerencias" { "Ver las sugerencias" } }
            } @else {
                p { "Si algo funciona, pero debería ser distinto, cuéntalo como una sugerencia." }
                p { a href="/sugerencias" { "Hacer una sugerencia" } }
            }
        }
    }
}

async fn requests(caller: Caller, Query(asked): Query<Listed>) -> Out<Page> {
    let cursor = asked.cursor.as_deref();
    let page = |title: &str| {
        Page::new(title, Section::None)
            .crumb("/support", "Ayuda")
            .actions(ui::btn("/support/nueva", "Pedir ayuda"))
    };
    if !caller.can("support:triage") {
        let mine = caller.read(|tx| support::mine(&Acting::own(tx)?, cursor, MANY))?;
        let more = mine.next_cursor.clone();
        let rows: Vec<Row> =
            mine.items.into_iter().map(|request| Row { request, from: None }).collect();
        return Ok(page("Mis solicitudes").body(html! {
            @if rows.is_empty() { p { "Todavía no has pedido ayuda. Lo que pidas y sus respuestas quedan aquí." } }
            @else { section { h2.sr { "Lo que pediste" } (listed(&rows)) } }
            (ui::pager(more.as_deref()))
        }));
    }
    let stage = asked.etapa.unwrap_or(Stage::Pending);
    let (rows, more, counts) = caller.read(|tx| {
        let found = support::queue(tx, stage, cursor, MANY)?;
        let counts: Vec<i64> =
            Stage::ALL.iter().map(|stage| support::queued(tx, *stage)).collect::<Result<_>>()?;
        Ok((rows(tx, found.items)?, found.next_cursor, counts))
    })?;
    let chips: Vec<_> = Stage::ALL
        .iter()
        .zip(&counts)
        .map(|(stage, count)| {
            let value = (*stage != Stage::Pending).then_some(stage.as_str());
            (value, format!("{} {}", stage.label(), fmt::int(*count)))
        })
        .collect();
    let current = (stage != Stage::Pending).then_some(stage.as_str());
    let nothing = match stage {
        Stage::Pending => "Nadie espera una respuesta.",
        Stage::Waiting => "Ninguna solicitud espera un dato de quien la hizo.",
        Stage::Ended => "Todavía no hay solicitudes terminadas.",
    };
    Ok(page("Solicitudes de ayuda").body(html! {
        (ui::chips("etapa", current, &chips))
        @if rows.is_empty() { p { (nothing) } }
        @else { section { h2.sr { (stage.label()) } (listed(&rows)) } }
        (ui::pager(more.as_deref()))
    }))
}
