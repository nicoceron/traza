//! What the workspace spent in a month, what is left and how each run ended.

use std::collections::BTreeMap;

use serde::Deserialize;
use traza_access::{
    plan::{self, AGAIN, Measure, Use},
    ui::plan_uses,
};
use traza_cases::screening::source_name;
use traza_db::{Actor, Names};
use traza_kit::{Month, Page as Slice, fmt, text::together, time, unchecked};
use traza_web::{
    Caller, Html, Out, Page, Query, Routes, html,
    ui::{self, Column, Mark, Section, Tone, chart::Chart},
};

use super::limits;
use crate::{
    budget::{Metric, Standing, Status},
    summary::{self, Breakdown, Shown, Summary},
    usage::{Attempt, Initiator, Outcome, Refusal, Workflow, why},
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/usage", page)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    mes: Option<Month>,
    resultado: Option<Shown>,
    cursor: Option<String>,
}
unchecked!(Asked);

struct View {
    summary: Summary,
    /// Units that asked each list.
    lists: Vec<(String, i64)>,
    /// Units of each month that has something, oldest first.
    months: Vec<(Month, i64)>,
    attempts: Slice<Attempt>,
    shown: Shown,
    titles: BTreeMap<String, String>,
    names: Names,
    /// What the plan of the workspace counts.
    plan: Vec<Use>,
}

impl View {
    /// Limits start again each month, so they only say something about the current one.
    fn current(&self) -> bool {
        self.summary.period == Month::of(self.summary.generated_at)
    }

    /// The limit that stops new runs first.
    fn tightest(&self) -> Option<&Status> {
        let limits = self.summary.budgets.iter().filter(|_| self.current());
        limits
            .filter(|status| status.budget.credential_id.is_none())
            .filter(|status| status.remaining.is_some())
            .min_by_key(|status| status.remaining)
    }

    /// The companies that the plan lets compare each month, when it has a limit.
    fn included(&self) -> Option<&Use> {
        let checks = self.plan.iter().find(|one| one.what == Measure::Checks);
        checks.filter(|one| self.current() && one.most.is_some())
    }

    /// What can still be done before a limit of the team stops new runs.
    fn left(&self) -> Option<(Metric, i64)> {
        self.tightest().and_then(|limit| Some((limit.budget.metric, limit.remaining?)))
    }
}

async fn page(caller: Caller, Query(asked): Query<Asked>) -> Out<Page> {
    let shown = asked.resultado.unwrap_or(Shown::All);
    let view = caller.read(|tx| {
        let attempts = summary::attempts(tx, asked.mes, shown, asked.cursor.as_deref(), 25)?;
        let summary = summary::summary(tx, asked.mes)?;
        Ok(View {
            lists: summary::by_list(tx, summary.period)?,
            summary,
            months: summary::months(tx)?,
            titles: summary::titles(tx, &attempts.items)?,
            names: tx.names()?,
            plan: plan::uses(tx)?,
            attempts,
            shown,
        })
    })?;
    let manages = caller.can("usage:manage");
    let used = view.summary.totals.attempts > 0;
    let page = Page::new("Consumo", Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .lead(lead(&view))
        .actions(html! { @if manages { (ui::btn(limits::NEW, "Poner un límite")) } });
    Ok(page.body(html! {
        (months(&view))
        (stopped(&view, manages))
        @if used { (figures(&view)) }
        @if view.current() { (plan_uses(&view.plan)) (limits_of(&view, manages)) }
        (unfinished(&view))
        @if view.summary.totals.units > 0 { (spent(&view)) }
        @if !used && view.months.is_empty() {
            (ui::empty(
                "Todavía nadie ha consultado una fuente desde un caso",
                "Cuando alguien revise las listas de un caso o programe un seguimiento, aquí verás cuánto se usó y cómo terminó cada consulta.",
                ui::btn("/cases", "Ver los casos"),
            ))
        }
        (by_month(&view))
        @if used { (runs(&view)) }
        (ui::more("Qué cuenta y qué no", html! {
            ul {
                li { "Una verificación completa cuenta una vez, aunque se repita." }
                li { "Lo que queda incompleto, falla, se cancela o reutiliza una respuesta no cuenta." }
                li { "Todo intento que empieza cuenta para un límite de intentos." }
                li { "El mes empieza a la medianoche del día primero, hora de Colombia." }
                li { "Aquí no aparece dinero, porque Traza no consulta fuentes pagas." }
            }
        }))
    }))
}

/// `Este mes van 12 verificaciones completas y quedan 38.`
fn lead(view: &View) -> String {
    let units = view.summary.totals.units;
    let done = fmt::count(units, "verificación completa", "verificaciones completas");
    if !view.current() {
        let verb = if units == 1 { "se hizo" } else { "se hicieron" };
        return format!("En {} {verb} {done}.", view.summary.period.label());
    }
    let (verb, done) = match units {
        0 => ("todavía no hay", "verificaciones completas".to_owned()),
        1 => ("va", done),
        _ => ("van", done),
    };
    // The limit that ends first is the one that says how much is left.
    let left = match view.left() {
        None if view.included().is_some() => String::new(),
        None => ". No hay límites".into(),
        Some((Metric::Units, 0)) => " y no queda ninguna".into(),
        Some((Metric::Units, 1)) => " y queda 1".into(),
        Some((Metric::Units, left)) => format!(" y quedan {}", fmt::int(left)),
        Some((Metric::Attempts, 0)) => " y no quedan intentos".into(),
        Some((Metric::Attempts, 1)) => " y queda 1 intento".into(),
        Some((Metric::Attempts, left)) => format!(" y quedan {} intentos", fmt::int(left)),
    };
    format!("Este mes {verb} {done}{left}.")
}

fn months(view: &View) -> Html {
    let now = Month::of(view.summary.generated_at);
    let mut known: Vec<Month> = view.months.iter().map(|(month, _)| *month).collect();
    known.extend([now, view.summary.period]);
    known.sort_unstable();
    known.dedup();
    if known.len() < 2 {
        return html! {};
    }
    let values: Vec<String> = known.iter().rev().map(ToString::to_string).collect();
    let options = known.iter().rev().zip(&values).map(|(month, value)| {
        // The current month is what the page shows without asking.
        ((*month != now).then_some(value.as_str()), month.label())
    });
    let options: Vec<_> = options.collect();
    let current = view.summary.period.to_string();
    ui::chips("mes", (!view.current()).then_some(current.as_str()), &options)
}

/// Nothing new starts, which is the first thing that people have to know.
fn stopped(view: &View, manages: bool) -> Html {
    let next = time::date(view.summary.ends_at.local_date());
    let Some(limit) = view.tightest().filter(|status| status.state == Standing::Exhausted) else {
        return match view.included() {
            Some(checks) if checks.left() == Some(0) => ended(checks, &next),
            _ => html! {},
        };
    };
    let title = match limit.budget.metric {
        Metric::Units => "Se acabaron las verificaciones de este mes",
        Metric::Attempts => "Se acabaron los intentos de este mes",
    };
    html! {
        section {
            h2 { (title) }
            p {
                "Traza no empieza consultas nuevas hasta el " (next) " o hasta que "
                @if manages { "subas el límite" } @else { "alguien suba el límite" }
                ". Las que ya empezaron terminan."
            }
            @if manages { div.row { (ui::btn(&limits::href(&limit.budget.budget_id), "Cambiar el límite")) } }
        }
    }
}

/// The companies of the plan ran out.
fn ended(checks: &Use, next: &str) -> Html {
    html! {
        section {
            h2 { "Ya no caben más empresas este mes" }
            p {
                "Tu plan incluye comparar " (fmt::count(checks.most.unwrap_or_default(), "empresa", "empresas"))
                " con listas cada mes. " (AGAIN) " Vuelve a empezar el " (next) ", o antes si cambias de plan."
            }
            div.row { (ui::btn("/suscripcion", "Ver los planes")) }
        }
    }
}

fn figures(view: &View) -> Html {
    let totals = &view.summary.totals;
    let mut rows = vec![(fmt::int(totals.units), "Verificaciones completas")];
    rows.push((fmt::int(totals.attempts - totals.refused), "Intentos"));
    let troubled = totals.partial + totals.failed + totals.cancelled + totals.interrupted;
    for (count, label) in [
        (troubled, "No terminaron bien"),
        (totals.reused, "Reutilizaron una respuesta"),
        (totals.refused, "No empezaron por falta de cupo"),
    ] {
        if count > 0 {
            rows.push((fmt::int(count), label));
        }
    }
    ui::figures(rows)
}

fn limits_of(view: &View, manages: bool) -> Html {
    let budgets = &view.summary.budgets;
    let row = |status: &Status| {
        let used = status.consumed + status.reserved;
        let share = match status.budget.limit {
            Some(0) => 100.0,
            Some(limit) => (used as f64 / limit as f64 * 100.0).min(100.0),
            None => 0.0,
        };
        let running = match status.reserved {
            0 => String::new(),
            n => format!(" y {} en curso", fmt::int(n)),
        };
        let value = match status.budget.limit {
            Some(limit) => {
                format!("{}{running} de {}", fmt::int(status.consumed), fmt::int(limit))
            }
            None => format!("{}{running}, sin límite", fmt::int(status.consumed)),
        };
        let name = limits::name(&status.budget, &view.names);
        (name, Some(limits::href(&status.budget.budget_id)), share, value)
    };
    html! {
        section {
            h2 { "Límites de este mes" }
            @if budgets.is_empty() {
                p {
                    "El equipo no ha puesto límites. Traza consulta las fuentes cada vez que alguien lo pide."
                    @if manages { " Si quieres controlar cuánto se usa, pon uno." }
                }
            } @else { (ui::figure_list(&budgets.iter().map(row).collect::<Vec<_>>())) }
        }
    }
}

fn unfinished(view: &View) -> Html {
    let lost = view.summary.expired_reservations;
    if lost == 0 || !view.current() {
        return html! {};
    }
    let title = fmt::count(
        lost,
        "intento empezó y no dijo cómo terminó",
        "intentos empezaron y no dijeron cómo terminaron",
    );
    ui::note(
        Tone::Info,
        &title,
        "Suele pasar cuando Traza se cierra a mitad de una consulta. Cuentan para un límite de \
         intentos y no como verificaciones completas. Vuelve a lanzar la consulta desde su caso.",
    )
}

/// Where the units went. Each list adds up the same units in a different way.
fn spent(view: &View) -> Html {
    let summary = &view.summary;
    let work = |row: &Breakdown| {
        let name = Workflow::parse(&row.key).map_or(row.key.as_str(), |kind| kind.label());
        (name.to_owned(), row.units)
    };
    let list = |(id, units): &(String, i64)| (list_name(id).to_owned(), *units);
    let person = |row: &Breakdown| {
        let (by, id) = row.key.split_once(':').unwrap_or(("", &row.key));
        (starter(by, id, &view.names), row.units)
    };
    html! {
        section {
            h2 { "En qué se fueron las verificaciones" }
            div.cols {
                section { h3 { "Tipo de trabajo" } (bars(summary.by_workflow.iter().map(work))) }
                @if !view.lists.is_empty() {
                    section {
                        h3 { "Fuente" }
                        (bars(view.lists.iter().map(list)))
                        @if view.lists.len() > 1 { p.muted { "Una verificación puede usar varias fuentes, así que esta lista puede sumar más que el total." } }
                    }
                }
                section {
                    h3 { "Quién las pidió" }
                    (bars(summary.by_initiator.iter().map(person)))
                    @if summary.by_initiator_truncated { p.muted { "Aquí ves los que más usaron." } }
                }
            }
        }
    }
}

fn bars(rows: impl Iterator<Item = (String, i64)>) -> Html {
    let rows: Vec<_> = rows.filter(|(_, units)| *units > 0).collect();
    let most = rows.iter().map(|(_, units)| *units).max().unwrap_or(1) as f64;
    let rows: Vec<_> = rows
        .into_iter()
        .map(|(name, units)| (name, None, units as f64 / most * 100.0, fmt::int(units)))
        .collect();
    ui::figure_list(&rows)
}

fn list_name(id: &str) -> &str {
    if id.contains("plist_") { "Listas propias" } else { source_name(id) }
}

/// Two lists by their names, or how many there were. The case behind the attempt names them all.
fn asked_lists(attempt: &Attempt) -> String {
    if attempt.sources.len() > 2 {
        return format!("{} listas", attempt.sources.len());
    }
    let mut names: Vec<&str> = attempt.sources.iter().map(|id| list_name(id)).collect();
    names.dedup();
    together(&names, "y")
}

/// Who started a run: a person, a key of another program or the schedule.
fn starter(by: &str, id: &str, names: &Names) -> String {
    match Initiator::parse(by) {
        Some(Initiator::Scheduler) if id == Actor::SYSTEM => "Traza, según lo programado".into(),
        Some(Initiator::Scheduler) => format!("Programado por {}", names.of(id)),
        Some(Initiator::Account) => format!("Clave de acceso {}", names.of(id)),
        Some(Initiator::Member) | None => names.of(id).to_owned(),
    }
}

fn by_month(view: &View) -> Html {
    let (Some((first, _)), Some((last, _))) = (view.months.first(), view.months.last()) else {
        return html! {};
    };
    if first == last {
        return html! {};
    }
    // Months without any run belong in the picture too.
    let mut rows: Vec<(String, Option<f64>)> = Vec::new();
    let mut month = *last;
    while month >= *first {
        let units =
            view.months.iter().find(|(known, _)| *known == month).map_or(0, |found| found.1);
        rows.push((month.label(), Some(units as f64)));
        month = month.previous();
    }
    rows.reverse();
    let (labels, values): (Vec<String>, Vec<Option<f64>>) = rows.into_iter().unzip();
    let chart = Chart {
        title: "Verificaciones completas por mes",
        note: "",
        axis: "Mes",
        format: &|value| fmt::float(value, 0),
    };
    html! { section { (chart.columns(&labels, &values)) } }
}

fn runs(view: &View) -> Html {
    let totals = &view.summary.totals;
    let count = |shown: Shown| match shown {
        Shown::All => totals.attempts,
        Shown::Unsuccessful => {
            totals.partial + totals.failed + totals.cancelled + totals.interrupted + totals.refused
        }
        Shown::Completed => totals.completed,
        Shown::Partial => totals.partial,
        Shown::Failed => totals.failed,
        Shown::Cancelled => totals.cancelled,
        Shown::Interrupted => totals.interrupted,
        Shown::Reused => totals.reused,
        Shown::Refused => totals.refused,
    };
    let chips: Vec<_> = Shown::ALL
        .iter()
        .filter(|shown| **shown == Shown::All || **shown == view.shown || count(**shown) > 0)
        .map(|shown| {
            let value = (*shown != Shown::All).then_some(shown.as_str());
            (value, format!("{} {}", shown.label(), fmt::int(count(*shown))))
        })
        .collect();
    let columns = [
        Column::new("Cuándo"),
        Column::new("Trabajo"),
        Column::new("Quién lo pidió"),
        Column::new("Cómo terminó"),
        Column::num("Cuenta"),
    ];
    html! {
        section {
            h2 { "Intentos" }
            (ui::chips("resultado", (view.shown != Shown::All).then_some(view.shown.as_str()), &chips))
            @if view.attempts.items.is_empty() { p { "No hay intentos con ese resultado en " (view.summary.period.label()) "." } }
            @else { (ui::table(columns).caption("Lo más reciente primero").rows(view.attempts.items.iter().map(|attempt| run(attempt, view)))) }
            (ui::pager(view.attempts.next_cursor.as_deref()))
        }
    }
}

fn run(attempt: &Attempt, view: &View) -> Vec<ui::Cell> {
    let lists = asked_lists(attempt);
    vec![
        time::moment(attempt.occurred_at).into(),
        ui::cell(html! {
            @if let Some(title) = view.titles.get(&attempt.case_id) {
                a href=(traza_cases::ui::href(&attempt.case_id, "")) { (title) }
            } @else { "Un caso que no puedes abrir" }
            small { (attempt.workflow.label()) @if !lists.is_empty() { ", " (lists) } }
        }),
        starter(&attempt.initiator, &attempt.principal_id, &view.names).into(),
        ui::cell(html! {
            (outcome(attempt.outcome))
            @if let Some(reason) = reason(attempt) { small { (reason) } }
        }),
        ui::cell(html! {
            (attempt.units)
            @if attempt.already_billed { small { "Ya había contado" } }
        }),
    ]
}

fn outcome(value: Outcome) -> Html {
    let mark = match value {
        Outcome::Completed | Outcome::Reused => Mark::Full,
        Outcome::Partial => Mark::Half,
        Outcome::Refused | Outcome::Cancelled => Mark::Stop,
        Outcome::Failed | Outcome::Interrupted => Mark::Due,
    };
    ui::mark(mark, value.label())
}

/// Why a run did not finish well, for someone who does not know its codes.
fn reason(attempt: &Attempt) -> Option<String> {
    if let Some(refusal) = &attempt.refusal {
        return Some(full(refusal));
    }
    if !matches!(attempt.outcome, Outcome::Partial | Outcome::Failed | Outcome::Interrupted) {
        return None;
    }
    let known = match &attempt.error_code {
        Some(code) => why(code).or(Some("Traza no pudo terminarlo")),
        None => attempt.outcome.reason(),
    };
    known.map(Into::into)
}

fn full(refusal: &Refusal) -> String {
    let taken = refusal.consumed + refusal.reserved;
    let unit = Metric::parse(&refusal.metric).map_or("intentos", limits::unit);
    format!("Ya iban {} de {} {unit}", fmt::int(taken), fmt::int(refusal.limit))
}
