//! Pages for whoever runs the sources and for whoever watches what the workspace spends.

mod decide;
mod limits;
mod meaning;
mod overview;
mod source;
mod tables;
mod usage;
mod version;
mod versions;
mod work;

use std::collections::BTreeMap;

use serde::Deserialize;
use traza_db::Tx;
use traza_kit::{At, Result, time, unchecked};
use traza_web::{
    Html, Routes, html,
    ui::{self, Mark, Tab},
    viewer,
};

use crate::{
    capability::{Serving, State},
    decision::Verdict,
    meaning::Standing,
};

pub(crate) fn routes() -> Routes {
    Routes::new()
        .merge(overview::routes())
        .merge(source::routes())
        .merge(decide::routes())
        .merge(versions::routes())
        .merge(version::routes())
        .merge(meaning::routes())
        .merge(usage::routes())
        .merge(limits::routes())
}

/// A form with a button and nothing to fill in.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Empty {}
unchecked!(Empty);

/// Where the switch for live questions and the downloads are.
const DATA: &str = "/datos";

/// Names of whoever decided something for everybody. They may belong to another workspace.
struct People(BTreeMap<String, String>);

impl People {
    fn read<'a>(tx: &Tx, ids: impl IntoIterator<Item = &'a str>) -> Result<Self> {
        let mut names = BTreeMap::new();
        for id in ids {
            if !names.contains_key(id) {
                names.insert(id.to_owned(), tx.name_of(id)?);
            }
        }
        Ok(Self(names))
    }

    fn of<'a>(&'a self, id: &'a str) -> &'a str {
        self.0.get(id).map_or(id, String::as_str)
    }
}

/// Address of the page of one source.
pub(crate) fn href(id: &str) -> String {
    format!("/source-operations/{id}")
}

/// Address of the page that explains what some data means.
pub(crate) fn meaning_href(mapping: &str) -> String {
    let query = url::form_urlencoded::Serializer::new(String::new())
        .append_pair("mapping", mapping)
        .finish();
    format!("/meaning-review?{query}")
}

/// The pages of whoever runs the sources. Each person sees the ones their role opens.
fn areas() -> Html {
    let can = |permission| viewer().is_some_and(|viewer| viewer.can(permission));
    let mut tabs = Vec::new();
    if can("source:operate") {
        tabs.push(Tab::new("/source-operations", "Fuentes"));
        tabs.push(Tab::new("/source-operations/versiones", "Versiones del directorio"));
    }
    if can("semantics:review") {
        tabs.push(Tab::new("/meaning-review", "Significado de los datos"));
    }
    ui::tabs("Administrar las fuentes", &tabs)
}

fn state(serving: &Serving) -> Html {
    let mark = match serving.state {
        State::Active => Mark::Full,
        State::Quarantined | State::Blocked => Mark::Due,
        State::Withdrawn => Mark::Stop,
    };
    ui::mark(mark, serving.state.label())
}

fn verdict(value: Verdict) -> Html {
    let mark = match value {
        Verdict::Passed => Mark::Full,
        Verdict::Attention | Verdict::Failed => Mark::Due,
        Verdict::Unknown => Mark::Open,
    };
    ui::mark(mark, value.label())
}

fn standing(value: Standing) -> Html {
    let mark = match value {
        Standing::Undecided => Mark::Open,
        Standing::Approved => Mark::Full,
        Standing::Rejected => Mark::Stop,
        Standing::Stale => Mark::Due,
    };
    ui::mark(mark, value.label())
}

/// A day, with its hour for whoever looks closer.
fn day(at: At) -> Html {
    html! { time datetime=(at) title=(time::moment(at)) { (time::date(at.local_date())) } }
}

/// `uno, dos y tres`
fn listed<T: AsRef<str>>(parts: &[T]) -> String {
    match parts {
        [] => String::new(),
        [only] => only.as_ref().into(),
        [first @ .., last] => {
            let first: Vec<&str> = first.iter().map(AsRef::as_ref).collect();
            let last = last.as_ref();
            // «y» sounds as «e» before the same vowel.
            let and = if last.to_lowercase().starts_with(['i', 'í']) { "e" } else { "y" };
            format!("{} {and} {last}", first.join(", "))
        }
    }
}
