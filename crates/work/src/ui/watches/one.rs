//! One watched company: what its lists say, what changed and how it is watched.

use serde::Deserialize;
use traza_cases::{Cases, ui::href, work::Revision};
use traza_db::{Names, Person, Tx};
use traza_kit::{At, Error, Result, Str, fmt, text::capital, time, unchecked};
use traza_source::{
    summary,
    usage::{self, Attempt},
};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, html, options, redirect, redirect_with,
    ui::{self, Column, Tone},
};

use super::{next, place};
use crate::{
    change::history,
    portfolio::Short,
    said::{self, Said},
    store::WRITE,
    ui::{WATCHES, button, changes, inner, people, review::by_hand, words},
    watch::{self, Content, Pace, Row, Update, Watch, run, schedule},
};

/// Readings that the page of a watch shows.
const READINGS: usize = 20;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Save {
    version: i64,
    title: Short,
    owner: Short,
    interval: i64,
    freshness: i64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Pause {
    version: i64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Nothing {}
unchecked!(Save, Pause, Nothing);

/// Everything that the page of a watch draws.
struct Sheet {
    row: Row,
    work: Revision,
    said: Said,
    /// Nobody can read it by itself until somebody saves it again.
    stopped: bool,
    readings: Vec<Attempt>,
    changes: Vec<changes::Told>,
    rules: String,
    names: Names,
    people: Vec<Person>,
}

impl Sheet {
    fn open(tx: &Tx, cases: &Cases, id: &str) -> Result<Self> {
        let row = watch::row(tx, id)?;
        let content = &row.watch.content;
        let work = cases.get(tx, &content.case_id, None)?;
        let filter = history::Filter { case: &content.case_id, ..history::Filter::default() };
        let found = history::inbox(tx, &filter, "", 10)?.items;
        Ok(Self {
            said: Said::of(&work),
            stopped: content.enabled && schedule::stopped(tx, cases, &row),
            readings: summary::under(tx, &format!("watch:{id}:"), READINGS)?,
            changes: changes::told(
                tx,
                cases,
                found.into_iter().filter(|change| change.watch_id == id),
            )?,
            rules: words::rules(tx, cases, &content.policy_version),
            names: tx.names()?,
            people: tx.people()?,
            work,
            row,
        })
    }

    /// Somebody is asking the lists now, or is about to because its hour came.
    fn reading(&self) -> bool {
        let watch = &self.row.watch;
        let due = watch.content.enabled && !self.stopped && watch.next_due <= At::now();
        due || self.row.lease.as_ref().is_some_and(|lease| lease.live(At::now()))
    }
}

pub(super) async fn one(caller: Caller, Path(id): Path<String>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let sheet = caller.read(|tx| Sheet::open(tx, cases, &id))?;
    let writes = caller.can(WRITE);
    let watch = &sheet.row.watch;
    let content = &watch.content;
    let (lists, closed) = by_hand(&caller, [&sheet.said]);
    Ok(inner(content.title.as_str(), WATCHES)
        .lead(if content.enabled {
            format!("Traza lee sus listas {}.", words::every(content.interval_hours))
        } else {
            "En pausa. Traza no lee sus listas hasta que alguien la reanude.".into()
        })
        .actions(html! {
            (ui::btn(&href(&content.case_id, ""), "Abrir el caso"))
            @if writes {
                @if content.enabled { (button(&format!("{}/leer", place(&id)), html! {}, "Leer ahora", "main")) }
                (button(&format!("{}/pausa", place(&id)), ui::hidden("version", watch.version), if content.enabled { "Pausar" } else { "Reanudar" }, ""))
            }
        })
        .body(html! {
            @if sheet.stopped {
                (ui::notice(Tone::Warn, "Traza ya no puede leerla por su cuenta", "Quien la guardó o quien responde por ella perdió el acceso, o el caso cambió. Guárdala otra vez con alguien del equipo a cargo."))
            }
            div id="vigilancia" .stack data-poll=[sheet.reading().then_some("2000")] {
                (stands(&sheet))
                (answers(&sheet, &closed))
                (found(&sheet))
                (readings(&sheet))
            }
            (lists)
            @if writes { (edit(&sheet)) }
        }))
}

fn stands(sheet: &Sheet) -> Html {
    let watch = &sheet.row.watch;
    html! {
        @if sheet.reading() { p.big data-say { "Leyendo las listas. Tarda unos segundos." } }
        @else if let (true, Some(code)) = (watch.content.enabled, &watch.last_error) {
            p.big { "La última lectura no terminó bien. " (words::reason(code)) }
        }
        (ui::facts([
            ("Estado", words::activity(watch.activity)),
            ("Última lectura completa", match watch.last_success { Some(at) => words::moment(at), None => html! { "Todavía no" } }),
            ("Próxima lectura", next(watch)),
            ("A cargo de", html! { (sheet.names.of(&watch.content.owner)) }),
            ("Reglas", html! { (sheet.rules) }),
        ]))
    }
}

/// What each list says today about the company.
fn answers(sheet: &Sheet, by_hand: &[&str]) -> Html {
    let checks = sheet.work.content.checks.iter();
    let rows = checks.filter_map(|check| {
        let item = said::answer(&sheet.work, check)?;
        // A list that nobody can ask from here is told apart, below.
        let id = item.source_identity.rsplit(':').next().unwrap_or_default();
        (item.complete || !by_hand.contains(&id)).then(|| {
            vec![
                ui::cell(html! { (check.label) }),
                ui::cell(traza_cases::ui::words::support(check)),
                ui::cell(words::moment(item.observed_at)),
            ]
        })
    });
    let rows: Vec<_> = rows.collect();
    html! {
        section {
            h2 { "Qué dicen las listas" }
            @if rows.is_empty() { p { "Todavía no hay ninguna respuesta guardada." } }
            @else {
                (words::verdict(&sheet.said, by_hand))
                (ui::table([Column::new("Lista"), Column::new("Resultado"), Column::fit("Leída")]).label("Qué dice cada lista").rows(rows))
            }
        }
    }
}

fn found(sheet: &Sheet) -> Html {
    html! {
        section {
            h2 { "Cambios encontrados" }
            @if sheet.changes.is_empty() { p { "Ninguno desde que se vigila." } }
            @else { (changes::items(&sheet.changes, &sheet.names, false)) }
        }
    }
}

fn readings(sheet: &Sheet) -> Html {
    if sheet.readings.is_empty() {
        return html! {};
    }
    let rows = sheet.readings.iter().map(|reading| {
        let why = reading.error_code.as_deref().and_then(usage::why);
        let why = why.or_else(|| reading.outcome.reason());
        vec![
            ui::cell(html! { (time::moment(reading.occurred_at)) }),
            ui::cell(
                html! { (reading.outcome.label()) @if let Some(why) = why { small { (why) } } },
            ),
            ui::cell(match reading.initiator.as_str() {
                "scheduler" => "Traza, a su hora".to_owned(),
                _ => sheet.names.of(&reading.principal_id).to_string(),
            }),
        ]
    });
    let title = fmt::count(sheet.readings.len() as i64, "lectura", "últimas lecturas");
    ui::more(
        &title,
        ui::table(["Cuándo", "Cómo terminó", "Quién la pidió"]).label("Lecturas").rows(rows),
    )
}

/// The paces to choose from, with the one that a watch has when it is not one of them.
fn paces(hours: i64) -> Vec<ui::Choice> {
    let mut paces = options!(Pace);
    if Pace::ALL.iter().all(|pace| pace.hours() != hours) {
        let label = words::every(hours);
        paces.push(ui::Choice::new(hours.to_string(), capital(&label)));
    }
    paces
}

fn edit(sheet: &Sheet) -> Html {
    let watch = &sheet.row.watch;
    let content = &watch.content;
    let late = [24, 48, 72, 168, 336, 720, 1440, 2160]
        .into_iter()
        .filter(|hours| *hours >= content.interval_hours);
    let mut late: Vec<i64> = late.chain([content.freshness_hours]).collect();
    late.sort_unstable();
    late.dedup();
    let late = late.into_iter().map(|hours| ui::Choice::new(hours.to_string(), words::long(hours)));
    ui::more(
        "Cambiar",
        ui::form(
            &place(&watch.watch_id),
            html! {
                div.fields.narrow {
                    (ui::hidden("version", watch.version))
                    (ui::text("title", "Nombre").value(&content.title).max(160))
                    (ui::select("interval", "Leer sus listas", paces(content.interval_hours)).value(content.interval_hours))
                    (ui::select("owner", "A cargo de", people(&sheet.people)).value(&content.owner))
                    (ui::select("freshness", "Avisar que está atrasada después de", late.collect()).value(content.freshness_hours))
                    (ui::submit("Guardar"))
                }
            },
        ),
    )
}

/// Saves other terms of a watch under the rules that its case follows today.
fn change(
    caller: &Caller,
    id: &str,
    version: i64,
    key: &traza_db::Key,
    edit: impl FnOnce(&mut Content),
) -> Result<Watch> {
    let cases = caller.get::<Cases>();
    caller
        .write(|tx| {
            let mut content = watch::get(tx, id)?.content;
            let work = cases.get(tx, &content.case_id, None)?;
            content.policy_version = Str::clip(crate::refresh::policy_of(&work));
            edit(&mut content);
            traza_kit::Check::check(&content)
                .map_err(|rule| Error::validation(rule.field, rule.code))?;
            watch::update(tx, cases, id, &Update { expected_version: version, content }, key)
        })
        .inspect(|watch| schedule::soon(caller, watch.tenant_id.clone()))
}

pub(super) async fn save(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Save>,
) -> Out<Response> {
    change(&caller, &id, form.version, &key, |content| {
        content.title = form.title;
        content.owner = form.owner;
        content.interval_hours = form.interval;
        content.freshness_hours = form.freshness;
    })?;
    Ok(redirect_with(place(&id), "Guardado"))
}

pub(super) async fn pause(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Pause>,
) -> Out<Response> {
    let watch = change(&caller, &id, form.version, &key, |content| {
        content.enabled = !content.enabled;
    })?;
    let said = if watch.content.enabled { "Traza vuelve a leer sus listas" } else { "En pausa" };
    Ok(redirect_with(place(&id), said))
}

pub(super) async fn read_now(
    caller: Caller,
    Path(id): Path<String>,
    Form(_, _): Form<Nothing>,
) -> Out<Response> {
    run::now(&caller, &id)?;
    Ok(redirect(place(&id)))
}
