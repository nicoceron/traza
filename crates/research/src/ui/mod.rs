//! Pages of investigations: the question, the plan that somebody approves, what it answered and
//! the records behind every sentence.

mod answers;
mod approve;
mod ask;
mod fields;
mod home;
mod orders;
mod plan;
mod query;
mod record;
mod records;
mod said;
mod sheet;

use std::borrow::Borrow;

use traza_cases::{Cases, WorkFilter};
use traza_kit::{At, Result, text::excerpt, time};
use traza_web::{
    Caller, Html, Page, Routes, html,
    ui::{self, Mark, Section},
};

use crate::run::{State, StepState};

pub use ask::{PATH as ASK, asks};
pub use record::facts;

pub const ASSETS: &[(&str, &[u8])] = &[
    ("answer.css", include_bytes!("../../assets/answer.css")),
    ("query.css", include_bytes!("../../assets/query.css")),
    ("query.js", include_bytes!("../../assets/query.js")),
];

pub const HERE: &str = "/investigations";
/// Where a question becomes a plan.
pub const NEW: &str = "/investigations/nueva";
/// Cases offered to somebody who chooses one.
const CASES: usize = 50;

pub fn routes() -> Routes {
    Routes::new()
        .merge(home::routes())
        .merge(approve::routes())
        .merge(answers::routes())
        .merge(records::routes())
        .merge(record::routes())
        .merge(plan::routes())
        .merge(orders::routes())
        .merge(query::routes())
        .merge(ask::routes())
}

fn page(title: impl Into<String>) -> Page {
    Page::new(title, Section::Research)
}

/// An address with its query.
pub fn address<V: AsRef<str>>(
    path: &str,
    query: impl IntoIterator<Item = (&'static str, V)>,
) -> String {
    let mut written = url::form_urlencoded::Serializer::new(String::new());
    for (name, value) in query {
        if !value.as_ref().is_empty() {
            written.append_pair(name, value.as_ref());
        }
    }
    let written = written.finish();
    if written.is_empty() { path.into() } else { format!("{path}?{written}") }
}

/// The page of one record.
pub fn record_href(investigation: &str, record: &str) -> String {
    format!("{HERE}/{investigation}/registros/{record}")
}

fn state(state: State) -> Html {
    let mark = match state {
        State::Queued => Mark::Open,
        State::Running => Mark::Half,
        State::Succeeded => Mark::Full,
        State::Partial | State::Failed => Mark::Due,
        State::Cancelled => Mark::Stop,
    };
    ui::mark(mark, state.label())
}

fn step_state(state: StepState) -> Html {
    let mark = match state {
        StepState::Queued => Mark::Open,
        StepState::Running => Mark::Half,
        StepState::Succeeded => Mark::Full,
        StepState::Partial | StepState::Failed => Mark::Due,
        StepState::Cancelled | StepState::Skipped => Mark::Stop,
    };
    ui::mark(mark, state.label())
}

/// A case that somebody may choose.
struct Named {
    case_id: String,
    revision: i64,
    name: String,
}

/// The cases that a person may choose, the latest first. Two with the same title say when each
/// one changed.
fn cases(caller: &Caller) -> Result<Vec<Named>> {
    if !caller.can("case:read") {
        return Ok(Vec::new());
    }
    let cases = caller.get::<Cases>();
    let open = caller.read(|tx| cases.revisions(tx, &WorkFilter::default(), None, CASES))?.items;
    let twice = |title: &str| open.iter().filter(|other| *other.title == *title).count() > 1;
    let named = open.iter().map(|work| {
        let when = if twice(&work.title) {
            format!(", {}", time::moment(work.updated_at))
        } else {
            String::new()
        };
        let name = format!("{}{when}", excerpt(&work.title, 70));
        Named { case_id: work.case_id.to_string(), revision: work.revision, name }
    });
    Ok(named.collect())
}

/// How long ago something was, with its exact moment for whoever points at it.
fn ago(at: At) -> Html {
    html! { time datetime=(at) title=(time::moment(at)) { (time::relative(at, At::now())) } }
}

/// A list of sentences, without marks for one alone.
fn sentences<T: Borrow<str>>(all: &[T]) -> Html {
    html! {
        @match all {
            [] => {},
            [one] => p { (one.borrow()) },
            many => ul { @for one in many { li { (one.borrow()) } } },
        }
    }
}
