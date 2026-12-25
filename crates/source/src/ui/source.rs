//! One source: whether it is open, what was found in it and what rests on it.

use serde::Deserialize;
use traza_db::Tx;
use traza_kit::{At, Result, fmt, time, unchecked};
use traza_net::{
    Access, Lake,
    lake::{Kind, PORTAL},
};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, redirect_with,
    ui::{self, Section, Tone},
};

use super::{
    DATA, Empty, People, day, href, listed, meaning_href, overview, standing, verdict, work,
};
use crate::{
    capability::{DIRECTORY, State},
    catalog,
    check::{self, Place, Seen},
    contract::{self, Contract},
    decision::{self, Decision},
    incident::{self, Incident},
    meaning::{self, Review, Standing},
    operations::{self, Detail},
    probe::{self, Outcome},
    reader::{self, COMPANIES, Change, Table},
    runtime::Limit,
};

/// Decisions that one page tells.
const TOLD: usize = 10;

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/source-operations/{id}", page)
        .form("/source-operations/{id}/comprobar", ask)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Past {
    /// Continue the history before this decision.
    antes: Option<i64>,
}
unchecked!(Past);

/// A table with the last time its stored copy and its source were compared.
struct Looked {
    table: &'static Table,
    copy: Option<Copy>,
    published: Option<Seen>,
}

struct Copy {
    downloaded: At,
    rows: u64,
    seen: Seen,
}

struct View {
    detail: Detail,
    people: People,
    cause: String,
    tables: Vec<Looked>,
    meanings: Vec<(&'static Contract, Standing)>,
    past: Vec<Event>,
    /// Where the history goes on.
    older: Option<String>,
}

enum Event {
    Decided(Decision),
    Found(Incident),
    Reviewed(Review),
}

impl Event {
    fn at(&self) -> At {
        match self {
            Self::Decided(decision) => decision.decided_at,
            Self::Found(incident) => incident.recorded_at,
            Self::Reviewed(review) => review.decided_at,
        }
    }

    fn by(&self) -> Option<&str> {
        match self {
            Self::Decided(decision) => Some(&decision.decided_by),
            Self::Found(_) => None,
            Self::Reviewed(review) => Some(&review.decided_by),
        }
    }
}

impl View {
    fn read(tx: &Tx, lake: &Lake, id: &str, before: Option<i64>) -> Result<Self> {
        let detail = operations::detail(tx, lake, id)?;
        let cause = if detail.overview.serving.state == State::Active {
            String::new()
        } else {
            overview::cause(tx, &detail.overview.serving)?
        };
        let tables = reader::tables(id).iter().map(|table| looked(tx, lake, table));
        let reviews = meaning::current(tx)?;
        let used = detail.overview.runtime.iter().flat_map(|now| &now.contracts);
        let meanings = used
            .filter(|reference| reference.used)
            .filter_map(|reference| contract::find(&reference.mapping_id))
            .map(|contract| {
                let review = reviews.iter().find(|review| review.mapping_id == contract.mapping_id);
                (contract, Standing::of(contract, review))
            })
            .collect();
        let (past, older) = history(tx, id, before)?;
        let people = People::read(tx, past.iter().filter_map(Event::by))?;
        Ok(Self {
            tables: tables.collect::<Result<_>>()?,
            detail,
            people,
            cause,
            meanings,
            past,
            older,
        })
    }
}

fn looked(tx: &Tx, lake: &Lake, table: &'static Table) -> Result<Looked> {
    let copy = lake.local(table.dataset)?.map(|copy| copy.manifest.clone());
    let seen = check::stored(lake, table)?;
    Ok(Looked {
        table,
        copy: copy.zip(seen).map(|(manifest, seen)| Copy {
            downloaded: manifest.finished_at.unwrap_or(manifest.started_at),
            rows: manifest.rows,
            seen,
        }),
        published: check::last(tx, table.dataset, Place::Published)?,
    })
}

/// Decisions, detected changes and reviews of its data together, newest first.
fn history(tx: &Tx, id: &str, before: Option<i64>) -> Result<(Vec<Event>, Option<String>)> {
    let page = decision::history(tx, id, before, TOLD)?;
    let from = page.next_cursor.as_ref().and(page.items.last()).map(|last| last.decided_at);
    let until = match before {
        Some(before) => decision::latest(tx, id, Some(before))?.map(|next| next.decided_at),
        None => None,
    };
    let found = incident::history(tx, id, 100)?.into_iter().map(Event::Found);
    let reviewed = meaning::about(tx, id, 100)?.into_iter().map(Event::Reviewed);
    let meanwhile = found.chain(reviewed).filter(|event| {
        from.is_none_or(|from| event.at() >= from) && until.is_none_or(|until| event.at() < until)
    });
    let mut events: Vec<Event> =
        page.items.into_iter().map(Event::Decided).chain(meanwhile).collect();
    events.sort_by_key(|event| std::cmp::Reverse(event.at()));
    Ok((events, page.next_cursor))
}

async fn page(caller: Caller, Path(id): Path<String>, Query(past): Query<Past>) -> Out<Page> {
    let lake = caller.get::<Lake>();
    let live = lake.net().access() != Access::Off;
    let view = caller.read(|tx| View::read(tx, lake, &id, past.antes))?;
    let binding = view.detail.overview.binding;
    Ok(Page::new(binding.label, Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .crumb("/source-operations", "Estado de las fuentes")
        .lead(lead(&view.detail))
        .actions(actions(&view.detail))
        .body(html! {
            div.split {
                div.stack {
                    @if view.detail.overview.serving.state != State::Active { (closed(&view)) }
                    section {
                        h2 { "Qué se comprobó" }
                        (ui::facts_lines(view.detail.overview.gates().into_iter().map(|gate| {
                            (gate.gate.label(), html! { (verdict(gate.state)) small { (gate.detail) } })
                        })))
                        @if !view.tables.is_empty() { (asking(&id, live)) }
                    }
                    (places(&view, &id))
                    section { h2 { "Qué depende de ella" } (work::list(&view.detail.impact)) }
                    (meanings(&view.meanings))
                    section { h2 { "Historia" } (told(&view)) }
                }
                aside.stack { (aside(&view)) }
            }
        }))
}

fn lead(detail: &Detail) -> Html {
    let source = &detail.overview;
    let description = source.binding.description;
    let here = source.runtime.as_ref().is_some_and(|now| now.configured);
    html! {
        @match (source.serving.state, here) {
            (State::Active, true) => { "En servicio. " (description) }
            (State::Active, false) => { "Esta instalación no guarda estos datos. " (description) }
            (closed, _) => {
                (closed.label())
                @if let Some(since) = source.serving.since { " desde el " (time::moment(since)) }
                ". " (description)
            }
        }
    }
}

fn actions(detail: &Detail) -> Html {
    let source = &detail.overview;
    let to = |step: &str| format!("{}/{step}", href(&source.binding.capability_id));
    html! {
        @match source.serving.state {
            State::Active => { (ui::btn(&to("pausar"), "Poner en pausa")) (ui::link_btn(&to("retirar"), "Retirar")) }
            State::Quarantined => { (ui::main_btn(&to("abrir"), "Volver a abrir")) (ui::link_btn(&to("retirar"), "Retirar")) }
            State::Withdrawn => (ui::main_btn(&to("abrir"), "Volver a abrir")),
            State::Blocked => {
                @if let Some(mapping) = source.serving.blocking_contracts.first() {
                    (ui::main_btn(&meaning_href(mapping), "Revisar el significado"))
                }
            }
        }
    }
}

/// Why it is closed, what people read meanwhile and how it opens again.
fn closed(view: &View) -> Html {
    let detail = &view.detail;
    let message = detail.overview.serving.customer_message.as_deref().unwrap_or_default();
    let broken: Vec<(&Table, Change)> = view.tables.iter().flat_map(breaking).collect();
    let damaged = detail
        .schema_incidents
        .iter()
        .any(|item| item.incident.first_observation.evidence.is_some());
    let directory = detail.overview.binding.capability_id == DIRECTORY;
    html! {
        section {
            h2 { "Por qué está cerrada" }
            @if detail.schema_incidents.is_empty() { p { (view.cause) } }
            @else {
                p { "Traza la cerró sola para no mostrar datos que no puede leer bien." }
                @if !broken.is_empty() {
                    (ui::table(["Columna", "Traza necesita", "La fuente trae"]).caption("Lo que cambió").rows(broken.iter().map(|(table, change)| vec![
                        ui::cell(html! { code { (change.column) } small { (table.role) } }),
                        change.expected.map_or("Cualquier dato", kind).into(),
                        change.now.map_or("Ya no está", kind).into(),
                    ])))
                    p { "Si la columna vuelve, Traza lo comprueba al abrir. Si el cambio es definitivo, la fuente sigue cerrada hasta que una versión nueva de Traza sepa leer el formato nuevo." }
                } @else if damaged && directory {
                    p { "Abre una versión que esté bien desde " a href="/source-operations/versiones" { "Versiones del directorio" } ", o descarga el directorio de nuevo." }
                } @else if damaged {
                    p { "Descarga la capa de nuevo y vuelve a abrirla. Traza comprueba el archivo antes de mostrarlo." }
                }
            }
            @if !message.is_empty() {
                (ui::note(Tone::Info, "Lo que leen quienes la necesitan", message))
            }
        }
    }
}

/// Columns that readers miss in the place they read a table from.
fn breaking(looked: &Looked) -> Vec<(&'static Table, Change)> {
    let seen = looked.copy.as_ref().map(|copy| &copy.seen).or(looked.published.as_ref());
    let changes = seen.map(|seen| looked.table.compare(&seen.columns).breaking);
    changes.into_iter().flatten().map(|change| (looked.table, change)).collect()
}

fn kind(kind: Kind) -> &'static str {
    match kind {
        Kind::Text => "Texto",
        Kind::Number => "Número",
        Kind::Date => "Fecha",
        Kind::Flag => "Sí o no",
        Kind::Json => "Estructura",
    }
}

fn asking(id: &str, live: bool) -> Html {
    html! {
        @if live {
            (ui::form(&format!("{}/comprobar", href(id)), html! {
                p { "Traza puede preguntarle a la fuente qué columnas publica hoy. Si falta una que necesita para responder, la fuente queda cerrada para todos." }
                div.row { button.btn type="submit" { "Comprobar el formato ahora" } }
            }))
        } @else {
            p.muted { "Las consultas en vivo están apagadas, así que Traza no puede preguntarle a la fuente si cambió." }
            div.row { (ui::small_btn(DATA, "Ver cómo se leen los datos")) }
        }
    }
}

/// Asks the source about its columns, on request.
async fn ask(caller: Caller, Path(id): Path<String>, Form(key, _): Form<Empty>) -> Out<Response> {
    caller.require("source:operate")?;
    catalog::find(&id).ok_or_else(crate::capability::unknown)?;
    let mut changed = false;
    if id == DIRECTORY {
        // The answer about its main table is a record of its own.
        let probe = probe::ask(&caller.app, &caller.actor, &key).await?;
        match probe.result.as_ref().map(|answer| answer.state) {
            Some(Outcome::Verified) => {}
            Some(Outcome::Drift) => changed = true,
            _ => {
                return Ok(redirect_with(
                    href(&id),
                    "La fuente no respondió, así que no se pudo comprobar",
                ));
            }
        }
    }
    let tables = reader::tables(&id).iter().filter(|table| id != DIRECTORY || *table != &COMPANIES);
    let found = check::look_at(&caller.app, &id, tables, true).await?;
    changed |= found.iter().any(|found| !found.changes.breaking.is_empty());
    let message = if changed {
        "La fuente ya no trae todo lo que Traza necesita"
    } else {
        "La fuente trae todas las columnas que Traza necesita"
    };
    Ok(redirect_with(href(&id), message))
}

/// Where a source is read from.
fn places(view: &View, id: &str) -> Html {
    let Some(now) = &view.detail.overview.runtime else { return html! {} };
    if view.tables.is_empty() {
        return html! {
            section {
                h2 { "De dónde sale" }
                ul { @for source in &now.sources { li { (source.role) } } }
            }
        };
    }
    html! {
        section {
            h2 { "De dónde sale" }
            (ui::table(["Tabla", "Copia guardada", "Lo que dijo la fuente"]).caption(fmt::count(view.tables.len() as i64, "tabla", "tablas")).rows(view.tables.iter().map(|looked| {
                vec![
                    ui::cell(html! { a href={ "https://" (PORTAL) "/d/" (looked.table.dataset) } target="_blank" rel="noopener noreferrer" { (looked.table.role) } }),
                    ui::cell(copy(looked)),
                    ui::cell(answered(looked)),
                ]
            })))
            @if id == DIRECTORY {
                div.row { (ui::small_btn("/source-operations/versiones", "Elegir la versión que todos leen")) }
            }
        }
    }
}

fn copy(looked: &Looked) -> Html {
    let Some(copy) = &looked.copy else {
        return html! { "Ninguna. " small { "Se consulta en vivo" } };
    };
    html! {
        (day(copy.downloaded))
        small { (fmt::count(copy.rows as i64, "fila", "filas")) }
        @if let Some(updated) = copy.seen.updated_at {
            small { "La fuente la actualizó el " (time::date(updated.local_date())) }
        }
        (missing(looked.table, &copy.seen))
    }
}

fn answered(looked: &Looked) -> Html {
    let Some(seen) = &looked.published else {
        return html! { span.muted { "Nadie le ha preguntado" } };
    };
    let whole = looked.table.compare(&seen.columns).breaking.is_empty();
    html! {
        @if whole { "Trae lo que Traza necesita" } @else { "Cambió de formato" }
        small { (time::moment(seen.observed_at)) }
        (missing(looked.table, seen))
    }
}

/// Columns that are gone, or that changed, in the words of the source.
fn missing(table: &Table, seen: &Seen) -> Html {
    let changes = table.compare(&seen.columns);
    let names = |changes: &[Change]| {
        listed(&changes.iter().map(|change| change.column).collect::<Vec<_>>())
    };
    html! {
        @if !changes.breaking.is_empty() { small { "Falta o cambió " (names(&changes.breaking)) } }
        @if !changes.minor.is_empty() { small { "Sin " (names(&changes.minor)) ", que Traza puede dejar en blanco" } }
    }
}

fn meanings(used: &[(&'static Contract, Standing)]) -> Html {
    let reviews = traza_web::viewer().is_some_and(|viewer| viewer.can("semantics:review"));
    html! {
        section {
            h2 { "Qué significan sus datos" }
            @if used.is_empty() { p { "Nadie ha escrito qué significa cada campo de esta fuente." } }
            @else {
                (ui::table(["Datos", "Revisión"]).caption(fmt::count(used.len() as i64, "descripción", "descripciones")).rows(used.iter().map(|(contract, now)| vec![
                    ui::cell(html! {
                        @if reviews { a href=(meaning_href(&contract.mapping_id)) { (contract.title) } }
                        @else { (contract.title) }
                    }),
                    ui::cell(standing(*now)),
                ])))
            }
        }
    }
}

fn told(view: &View) -> Html {
    let entries: Vec<_> = view
        .past
        .iter()
        .map(|event| match event {
            Event::Decided(decision) => (
                decision.decided_at,
                html! { (overview::action(decision, view.people.of(&decision.decided_by))) },
                Some(html! { (decision.reason) }),
            ),
            Event::Found(incident) => (
                incident.recorded_at,
                html! { "Traza la cerró sola" },
                Some(html! { (incident::message(&incident.first_observation)) }),
            ),
            Event::Reviewed(review) => (
                review.decided_at,
                html! { (view.people.of(&review.decided_by)) " " (overview::reviewed(review)) },
                Some(html! { (review.rationale) }),
            ),
        })
        .collect();
    html! {
        @if entries.is_empty() { p { "Nadie la ha cerrado desde que se instaló Traza." } }
        @else { (ui::history(&entries)) }
        @if let Some(older) = &view.older {
            div.row { (ui::small_btn(&format!("{}?antes={older}", href(&view.detail.impact.capability_id)), "Ver decisiones anteriores")) }
        }
    }
}

fn aside(view: &View) -> Html {
    let source = &view.detail.overview;
    let runtime = source.runtime.as_ref();
    let limits: Vec<_> = runtime.iter().flat_map(|now| &now.budgets).filter_map(limit).collect();
    let shared: Vec<_> = runtime
        .iter()
        .flat_map(|now| &now.run_store_shared_with)
        .filter_map(|id| catalog::find(id))
        .collect();
    let runs = runtime.map(|now| now.runs.as_slice()).unwrap_or_default();
    html! {
        section {
            h2 { "Dónde aparece" }
            ul { @for surface in source.binding.surfaces { li { (surface) } } }
        }
        @if !runs.is_empty() {
            section {
                h2 { "Últimas lecturas" }
                (ui::facts_lines(runs.iter().take(5).map(|run| {
                    (time::moment(run.started_at), html! { (run.label()) @if let Some(bytes) = run.retained_bytes { small { (fmt::bytes(bytes)) } } })
                })))
            }
        }
        @if !limits.is_empty() {
            section { h2 { "Límites de cada lectura" } (ui::facts_lines(limits)) }
        }
        @if !shared.is_empty() {
            section {
                h2 { "Usa las mismas tablas" }
                ul { @for other in shared { li { a href=(href(&other.capability_id)) { (other.label) } } } }
            }
        }
    }
}

fn limit(limit: &Limit) -> Option<(&'static str, Html)> {
    Some(match limit.name {
        "max_response_bytes" => ("Tamaño de la respuesta", html! { (fmt::bytes(limit.value)) }),
        "source_timeout" => ("Tiempo de espera", html! { (limit.value) " segundos" }),
        "retention_seconds" => {
            ("Vuelve a preguntar después de", html! { (limit.value / 60) " minutos" })
        }
        "max_rows" => ("Filas de una versión", html! { (fmt::int(limit.value)) }),
        "max_bytes" => ("Tamaño de una versión", html! { (fmt::bytes(limit.value)) }),
        _ => return None,
    })
}
