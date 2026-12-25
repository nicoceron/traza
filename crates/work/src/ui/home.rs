//! The first page of this part, and what it shows of itself on the first page of Traza.

use chrono::TimeDelta;
use serde::Deserialize;
use traza_cases::{Cases, ui::href};
use traza_db::{Names, Tx};
use traza_kit::{At, Result, choice, fmt, unchecked};
use traza_web::{
    Caller, Html, Out, Query, Response, Routes,
    axum::response::IntoResponse,
    html, redirect,
    ui::{self, Column, Item, Mark},
};

use super::{
    BATCHES, CHANGES, PORTFOLIOS, WATCHES, changes, follows, listing, new_batch, watches, words,
};
use crate::{
    batch,
    change::{State, history},
    follow, portfolio, store,
    store::{READ, WRITE},
    unfinished::{self, About, Kind, Run},
    watch::{self, Activity, Pace, Watch},
};

/// Changes, runs and dates that each part shows before its own page.
const FEW: usize = 5;
/// Days ahead that somebody wants to see.
const AHEAD: i64 = 7;
/// Watches that are read to say what comes next.
const MOST: usize = 5_000;

pub fn routes() -> Routes {
    Routes::new().page("/work", home)
}

choice! {
    /// Parts of this page in the first version of Traza, whose links still work.
    enum Tab {
        Portfolios = "portfolios" => "Portafolios",
        Batches = "batches" => "Revisiones",
        Watches = "watches" => "Empresas vigiladas",
        Changes = "changes" => "Cambios",
    }
}

#[derive(Default, Deserialize)]
#[serde(default)]
struct Old {
    tab: Option<Tab>,
    batch: Option<String>,
    watch: Option<String>,
}
unchecked!(Old);

impl Old {
    fn place(&self) -> Option<String> {
        Some(match (self.tab?, &self.batch, &self.watch) {
            (Tab::Batches, Some(batch), _) => format!("{}/{batch}", BATCHES.0),
            (Tab::Watches, _, Some(watch)) => watches::place(watch),
            (Tab::Batches, ..) => BATCHES.0.into(),
            (Tab::Watches, ..) => WATCHES.0.into(),
            (Tab::Portfolios, ..) => PORTFOLIOS.0.into(),
            (Tab::Changes, ..) => CHANGES.0.into(),
        })
    }
}

/// Something with a date that is about to come.
struct Due {
    at: At,
    href: String,
    title: String,
    what: String,
    owner: String,
}

async fn home(caller: Caller, Query(old): Query<Old>) -> Out<Response> {
    if let Some(place) = old.place() {
        return Ok(redirect(place));
    }
    let cases = caller.get::<Cases>();
    let starts = caller.can("case:create") && caller.can(WRITE);
    let made = follow::made(&caller);
    let page = caller.read(|tx| {
        let news = follows::news::latest(tx, made, 5)?;
        let follows = !follow::things(tx, made)?.is_empty();
        // Somebody who may not open cases can still follow what is public.
        if !tx.can(READ) {
            let body = html! {
                @if let Some(news) = &news { (news) }
                @else if follows { (quiet()) }
                @else { (first(false, false)) }
            };
            return listing(tx, "Seguimiento", body);
        }
        let names = tx.names()?;
        let watched = watch::board(tx, MOST)?;
        let waiting = waiting(tx, cases, &names)?;
        let running = running(tx)?;
        let due = due(tx, cases)?;
        let empty = !follows
            && watched.is_empty()
            && batch::recent(tx, None, 1)?.0.is_empty()
            && portfolio::all(tx)?.is_empty();
        let body = html! {
            @if let Some(news) = &news { (news) }
            @if let Some(waiting) = &waiting { (waiting) }
            @if let Some(running) = &running { (running) }
            @if !watched.is_empty() { (reads(&watched)) }
            @if !due.is_empty() { (reviews(&due, &names)) }
            @if empty { (first(starts, true)) }
            @else if news.is_none() && waiting.is_none() && running.is_none() && due.is_empty() {
                (quiet())
            }
        };
        listing(tx, "Seguimiento", body)
    })?;
    Ok(page
        .actions(html! { @if starts { (ui::main_btn(new_batch::NEW, "Revisar empresas")) } })
        .into_response())
}

fn quiet() -> Html {
    html! { p { "No hay novedades, cambios por revisar ni nada en curso." } }
}

/// What this part does, for a workspace that has not used it. `cases` tells whether whoever
/// looks may open them.
fn first(starts: bool, cases: bool) -> Html {
    let watch = format!("{}?vigilar={}", new_batch::NEW, Pace::Week);
    html! {
        section {
            h2 { "Deja de repetir la misma revisión a mano" }
            ul.starts {
                li { a href=(follow::HERE) {
                    strong { "Seguir entidades, contratos y búsquedas" }
                    span { "Traza los mira cada mañana y te dice qué hay de nuevo, con lo que decía antes y lo que dice ahora." }
                } }
                @if starts {
                    li { a href=(new_batch::NEW) {
                        strong { "Revisar muchas empresas de una vez" }
                        span { "Pega sus NIT o sube tu archivo. Traza busca cada una en las listas oficiales y te dice cuáles mirar." }
                    } }
                    li { a href=(watch) {
                        strong { "Enterarte cuando algo cambie" }
                        span { "Traza vuelve a leer las listas cada semana, o cuando digas, y avisa si una empresa aparece en una nueva." }
                    } }
                }
                @if cases {
                    li { a href="/work/portafolios" {
                        strong { "Repartir las empresas en grupos" }
                        span { "Proveedores, clientes o lo que uses, cada empresa con quien responde por ella y la fecha en que toca volver a mirarla." }
                    } }
                }
            }
        }
    }
}

/// Changes that nobody has looked at, if there are any.
fn waiting(tx: &Tx, cases: &Cases, names: &Names) -> Result<Option<Html>> {
    let filter = history::Filter { state: Some(State::Open), ..history::Filter::default() };
    let open = history::inbox(tx, &filter, "", FEW)?.items;
    if open.is_empty() {
        return Ok(None);
    }
    let told = changes::told(tx, cases, open)?;
    let title = fmt::count(history::waiting(tx)?, "cambio por revisar", "cambios por revisar");
    Ok(Some(html! {
        section {
            div.row.between { h2 { (title) } a href=(CHANGES.0) { "Ver todos" } }
            (changes::items(&told, names, true))
        }
    }))
}

/// Runs of every kind that have not finished.
fn running(tx: &Tx) -> Result<Option<Html>> {
    let found = unfinished::list(tx, None, None, FEW)?;
    if found.items.is_empty() {
        return Ok(None);
    }
    Ok(Some(html! {
        section {
            h2 { "En curso" }
            (ui::items(found.items.iter().map(run)))
            @if found.next_cursor.is_some() { p { "Hay más en curso. Aquí están los últimos." } }
        }
    }))
}

fn run(run: &Run) -> Item {
    let (what, to) = match &run.about {
        About::Batch { .. } => (Kind::Batch, format!("{}/{}", BATCHES.0, run.resource_id)),
        About::Watch { watch_id, .. } => (Kind::Watch, watches::place(watch_id)),
        About::CaseReport { case_id, .. } => (Kind::Report, href(case_id, "informes")),
        About::Investigation { investigation_id, .. } => {
            (Kind::Investigation, format!("/investigations/{investigation_id}"))
        }
    };
    let what = match what {
        Kind::Batch => "Revisión de varias empresas",
        Kind::Watch => "Lectura de una empresa vigilada",
        Kind::Report => "Informe",
        Kind::Investigation => "Pregunta",
    };
    let begun = run.state == "running";
    let state = if begun { (Mark::Half, "En curso") } else { (Mark::Open, "Por empezar") };
    Item::new(to, &run.title)
        .meta(what)
        .meta(words::moment(run.created_at))
        .aside(ui::mark(state.0, state.1))
}

/// How the watched companies are doing, in two sentences.
fn reads(watched: &[Watch]) -> Html {
    let count = |has: &dyn Fn(&Watch) -> bool| watched.iter().filter(|watch| has(watch)).count();
    let active = count(&|watch| watch.content.enabled);
    let behind =
        count(&|watch| matches!(watch.activity, Activity::Failed | Activity::Overdue)) as i64;
    let next = watched.iter().filter(|watch| watch.content.enabled).min_by_key(|w| w.next_due);
    html! {
        section {
            div.row.between { h2 { "Empresas vigiladas" } a href=(WATCHES.0) { "Ver todas" } }
            p {
                @match active {
                    0 => "Todas están en pausa.",
                    1 => "Traza vigila una empresa.",
                    many => { "Traza vigila " (fmt::int(many as i64)) " empresas." }
                }
                @if let Some(next) = next {
                    " La próxima lectura es la de " a href=(watches::place(&next.watch_id)) { (next.content.title) } ", " (watches::next(next)) "."
                }
            }
            @if behind > 0 {
                p { a href={ (WATCHES.0) "?ver=atencion" } { (fmt::count(behind, "empresa no se pudo leer a tiempo", "empresas no se pudieron leer a tiempo")) } }
            }
        }
    }
}

/// Companies of a portfolio that somebody has to look at soon, or should have already.
fn due(tx: &Tx, cases: &Cases) -> Result<Vec<Due>> {
    let limit = tx.now() + TimeDelta::days(AHEAD);
    let mut due = Vec::new();
    for portfolio in portfolio::all(tx)? {
        for member in &*portfolio.content.members {
            let Some(at) = member.next_review.filter(|at| *at <= limit) else { continue };
            due.push((
                at,
                portfolio.portfolio_id.clone(),
                portfolio.content.title.to_string(),
                member.clone(),
            ));
        }
    }
    due.sort_by_key(|(at, ..)| *at);
    let mut found = Vec::new();
    for (at, id, group, member) in due {
        if found.len() == 2 * FEW {
            break;
        }
        let work = match cases.get(tx, &member.case_id, None) {
            Ok(work) => work,
            Err(error) if store::unavailable(&error) => continue,
            Err(error) => return Err(error),
        };
        found.push(Due {
            at,
            href: format!("{}/{id}/{}", PORTFOLIOS.0, member.case_id),
            title: work.title.to_string(),
            what: group,
            owner: member.owner.to_string(),
        });
    }
    Ok(found)
}

fn reviews(due: &[Due], names: &Names) -> Html {
    let columns = [Column::new("Empresa"), Column::new("Toca"), Column::new("A cargo de")];
    let rows = due.iter().map(|item| {
        vec![
            ui::cell(html! { a href=(item.href) { (item.title) } small { (item.what) } }),
            ui::cell(traza_cases::ui::words::deadline(item.at.local_date())),
            ui::cell(names.of(&item.owner)),
        ]
    });
    html! {
        section {
            h2 { "Toca volver a mirarlas" }
            (ui::table(columns).label("Empresas que toca volver a mirar").rows(rows))
        }
    }
}

/// What the first page of Traza shows of this part, when it has something to say to whoever
/// opens it.
pub fn pending(tx: &Tx, cases: &Cases, made: bool) -> Result<Option<Html>> {
    let news = if tx.can(follow::READ) { follows::news::latest(tx, made, 3)? } else { None };
    let (waiting, running) =
        if tx.can(READ) { (waiting(tx, cases, &tx.names()?)?, running(tx)?) } else { (None, None) };
    let something = news.is_some() || waiting.is_some() || running.is_some();
    Ok(something.then(|| {
        html! {
            @if let Some(news) = news { (news) }
            @if let Some(waiting) = waiting { (waiting) }
            @if let Some(running) = running { (running) }
        }
    }))
}
