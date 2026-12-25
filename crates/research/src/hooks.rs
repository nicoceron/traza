//! What this slice adds to the rest of Traza: the records that a case took from an investigation,
//! and the investigations that the search box finds.

use serde::Deserialize;
use traza_cases::{
    Hook,
    work::{Evidence, EvidenceKind},
};
use traza_kit::{Result, text::words};
use traza_web::{Caller, Finder, Hit, Html, html, ui::btn};

use crate::{
    observe::Observation,
    store::{self, READ, RUN},
    ui::{self, HERE},
};

/// Words that begin a question.
const BEGINS: [&str; 13] = [
    "que", "quien", "quienes", "cual", "cuales", "cuanto", "cuantos", "cuanta", "cuantas", "como",
    "donde", "cuando", "por",
];

pub struct Hooks;

impl Hook for Hooks {
    fn show(&self, item: &Evidence) -> Option<Html> {
        if item.kind != EvidenceKind::Investigation {
            return None;
        }
        let found = Observation::deserialize(item.payload.get("observation")?).ok()?;
        let page = ui::record_href(&found.investigation_id, &found.observation_id);
        Some(html! {
            (ui::facts(&found))
            p { a href=(page) { "Ver el registro en la investigación" } }
        })
    }

    fn ways(&self, caller: &Caller, case: &str) -> Result<Option<Html>> {
        let href = ui::address(ui::ASK, [("caso", case)]);
        Ok(ui::asks(caller)?.then(|| btn(&href, "Preguntar sobre el caso")))
    }
}

/// Saved investigations by the words of their question, and a way to begin with a new one.
pub struct Saved;

impl Finder for Saved {
    fn find(&self, caller: &Caller, query: &str, limit: usize) -> Result<Vec<Hit>> {
        if !caller.can(READ) || caller.viewer.tenant.is_none() {
            return Ok(Vec::new());
        }
        let mut hits = if question(query) { begin(caller, query)? } else { Vec::new() };
        let found = caller.read(|tx| store::about(tx, query, limit))?;
        let hit = |(id, title, state): (String, String, Option<crate::run::State>)| Hit {
            group: "Investigaciones",
            title,
            detail: state.map_or("Sin empezar", |state| state.label()).into(),
            href: format!("{HERE}/{id}"),
        };
        hits.extend(found.into_iter().map(hit));
        Ok(hits)
    }
}

/// Whether somebody wrote a question, and not the name of something.
fn question(query: &str) -> bool {
    let begins = |word: &String| BEGINS.contains(&word.as_str());
    let words = words(query);
    words.len() > 2 && (query.contains(['¿', '?']) || words.first().is_some_and(begins))
}

fn begin(caller: &Caller, query: &str) -> Result<Vec<Hit>> {
    let hit = |title: &str, detail: &str, path| Hit {
        group: "Investigaciones",
        title: title.into(),
        detail: detail.into(),
        href: ui::address(path, [("pregunta", query)]),
    };
    let ask = hit("Preguntarle a Claude", "Lee las fuentes y responde", ui::ASK);
    let plan = hit("Preparar un plan", "Traza propone qué consultar", ui::NEW);
    let ways = [ui::asks(caller)?.then_some(ask), caller.can(RUN).then_some(plan)];
    Ok(ways.into_iter().flatten().collect())
}
