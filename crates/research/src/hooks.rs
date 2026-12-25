//! What this slice adds to the rest of Traza: the records that a case took from an investigation,
//! and the investigations that the search box finds.

use serde::Deserialize;
use traza_cases::{
    Hook,
    work::{Evidence, EvidenceKind},
};
use traza_kit::Result;
use traza_web::{Caller, Finder, Hit, Html, html};

use crate::{
    observe::Observation,
    store::{self, READ},
    ui::{self, HERE},
};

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
}

/// Saved investigations by the words of their question.
pub struct Saved;

impl Finder for Saved {
    fn find(&self, caller: &Caller, query: &str, limit: usize) -> Result<Vec<Hit>> {
        if !caller.can(READ) || caller.viewer.tenant.is_none() {
            return Ok(Vec::new());
        }
        let found = caller.read(|tx| store::about(tx, query, limit))?;
        let hit = |(id, title, state): (String, String, Option<crate::run::State>)| Hit {
            group: "Investigaciones",
            title,
            detail: state.map_or("Sin empezar", |state| state.label()).into(),
            href: format!("{HERE}/{id}"),
        };
        Ok(found.into_iter().map(hit).collect())
    }
}
