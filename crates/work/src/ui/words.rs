//! How this part reads: states, hours and what the lists say of a company.

use traza_cases::Cases;
use traza_db::Tx;
use traza_kit::{At, fmt, text::together, time};
use traza_source::usage;
use traza_web::{
    Html, html,
    ui::{self, Line, Mark, Tone},
};

use crate::{
    batch::BatchState,
    refresh::NO_POLICY,
    said::{Reach, Said, Verdict, lists_said},
    watch::{Activity, Pace},
};

pub fn batch(state: BatchState) -> Html {
    let mark = match state {
        BatchState::Queued => Mark::Open,
        BatchState::Running => Mark::Half,
        BatchState::Completed => Mark::Full,
        BatchState::Partial => Mark::Due,
        BatchState::Cancelled => Mark::Stop,
    };
    ui::mark(mark, state.label())
}

pub fn activity(value: Activity) -> Html {
    let mark = match value {
        Activity::New => Mark::Open,
        Activity::Current => Mark::Full,
        Activity::Overdue | Activity::Failed => Mark::Due,
        Activity::Paused => Mark::Stop,
    };
    ui::mark(mark, value.label())
}

/// `cada semana`, `cada 36 horas`.
pub fn every(hours: i64) -> String {
    let known = Pace::ALL.iter().find(|pace| pace.hours() == hours);
    match known {
        Some(pace) => pace.label().to_lowercase(),
        None if hours % 24 == 0 => format!("cada {} días", hours / 24),
        None => format!("cada {}", fmt::count(hours, "hora", "horas")),
    }
}

/// `7 días`, `36 horas`.
pub fn long(hours: i64) -> String {
    if hours % 24 == 0 {
        fmt::count(hours / 24, "día", "días")
    } else {
        fmt::count(hours, "hora", "horas")
    }
}

/// How long ago something was, with its exact moment for whoever points at it.
pub fn moment(at: At) -> Html {
    html! { span title=(time::moment(at)) { (time::relative(at, At::now())) } }
}

/// Why something did not end well, as a sentence.
pub fn reason(code: &str) -> String {
    format!("{}.", usage::why(code).unwrap_or("No se pudo terminar"))
}

/// What the lists say of a company. `by_hand` are the lists that nobody can expect an answer
/// from, which a page says once for all its companies.
pub fn verdict(said: &Said, by_hand: &[&str]) -> Html {
    let missing = said.missing(by_hand);
    html! {
        @match said.verdict() {
            Verdict::Open => (ui::line_with(Line::Review, &format!("Posible coincidencia en {}", together(&said.open, "y")))),
            Verdict::On => (ui::line_with(Line::Verified, &format!("Está en {}", together(&said.on, "y")))),
            Verdict::Clean => (ui::line_with(Line::Rule, &format!("Sin coincidencias en {}", lists_said(said.clean)))),
            Verdict::Nothing => (ui::line_with(Line::Missing, "Ninguna lista ha respondido")),
        }
        @if said.verdict() != Verdict::Nothing {
            @match missing.len() {
                0 => {},
                1 | 2 => small { "No se pudo leer " (together(&missing, "y")) },
                many => small { "No se pudieron leer " (lists_said(many)) },
            }
        }
    }
}

/// The rules that a batch or a watch names. Before policies had versions of their own, people
/// wrote the name of the one they followed.
pub fn rules(tx: &Tx, cases: &Cases, binding: &str) -> String {
    if binding == NO_POLICY {
        return "Todas las listas oficiales, sin política".into();
    }
    let exact = binding.split_once('@').and_then(|(id, rest)| {
        let revision = rest.split_once(':')?.0.parse().ok()?;
        cases.policy(tx, id, Some(revision), true).ok()
    });
    exact.map_or_else(
        || binding.to_owned(),
        |policy| format!("{}, versión {}", policy.content.name, policy.revision),
    )
}

/// What this installation cannot read by itself: some lists, or all of them.
pub fn reach(reach: &Reach) -> Html {
    if let Some(error) = &reach.off {
        return traza_market::unread_all(&[("las listas oficiales", error)]);
    }
    if reach.by_hand.is_empty() {
        return html! {};
    }
    let title = format!("Falta que mires {}", lists_said(reach.by_hand.len()));
    let why = if reach.by_hand.len() == 1 {
        "Traza no la puede leer por su cuenta en esta instalación. Busca ahí a la empresa antes de decidir."
    } else {
        "Traza no las puede leer por su cuenta en esta instalación. Busca ahí a la empresa antes de decidir."
    };
    ui::notice(
        Tone::Info,
        &title,
        html! {
            p { (why) }
            ul { @for list in &reach.by_hand {
                li { a href=(list.page) target="_blank" rel="noreferrer" { (list.name()) } }
            } }
        },
    )
}
