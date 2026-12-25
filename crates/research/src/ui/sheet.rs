//! What the pages of one investigation share: its question, the run they show and the way from
//! one to another.

use std::collections::BTreeMap;

use serde::Deserialize;
use traza_db::{Names, Tx};
use traza_kit::{At, Result, text::excerpt, time, unchecked};
use traza_market::companies::Directory;
use traza_web::{
    Caller, Html, Page, ToHtml, html,
    ui::{self, Origin, Tab, Tone},
};

use super::{HERE, address, page};
use crate::{
    observe::{Draft, Kind, Observation},
    run,
    store::{self, Investigation, RUN, RunSummary},
    summary::{self, Told},
    words,
};

/// Longest question that still reads as a title.
const TITLE: usize = 140;
/// Sources named at the foot of a page.
const SOURCES: usize = 14;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Which {
    pub run: Option<String>,
}
unchecked!(Which);

pub struct Sheet {
    pub saved: Investigation,
    /// Nothing, until somebody starts the plan.
    pub told: Option<Told>,
    pub names: Names,
}

impl Sheet {
    /// The investigation with one of its runs, the last one when none is named.
    pub fn open(tx: &Tx, id: &str, run: Option<&str>) -> Result<Self> {
        let saved = store::get(tx, id, None)?;
        let run = run.or(saved.runs.first().map(|run| run.run_id.as_str()));
        let told = run.map(|run| summary::of_run(tx, run)).transpose()?;
        if told.as_ref().is_some_and(|told| told.run.investigation_id != id) {
            return Err(run::missing());
        }
        Ok(Self { told, names: tx.names()?, saved })
    }

    fn last(&self) -> Option<&RunSummary> {
        self.saved.runs.first()
    }

    /// The run of the page, when it is not the last one.
    pub fn earlier(&self) -> Option<&Told> {
        let last = self.last()?;
        self.told.as_ref().filter(|told| told.run.run_id != last.run_id)
    }

    /// An address of this investigation that stays on the same run.
    pub fn href(&self, rest: &str) -> String {
        let run = self.earlier().map(|told| told.run.run_id.as_str()).unwrap_or_default();
        address(&format!("{HERE}/{}{rest}", self.saved.investigation_id), [("run", run)])
    }

    /// The records that one step found.
    pub fn records_href(&self, step: &str) -> String {
        let run = self.earlier().map(|told| told.run.run_id.as_str()).unwrap_or_default();
        let path = format!("{HERE}/{}/registros", self.saved.investigation_id);
        address(&path, [("run", run), ("paso", step)])
    }

    /// Whether the person can change the investigation, which is only done from its last run.
    pub fn changes(&self, caller: &Caller) -> bool {
        caller.can(RUN) && self.earlier().is_none()
    }

    /// Records of the run: what was found, without what only says that something was asked.
    pub fn records(&self) -> impl Iterator<Item = &Observation> {
        let all = self.told.iter().flat_map(|told| &told.observations);
        all.filter(|item| !item.kind.is_reading())
    }

    pub fn tabs(&self) -> Html {
        ui::tabs(
            "Partes de la investigación",
            &[
                Tab::new(self.href(""), "Respuestas"),
                Tab::new(self.href("/registros"), "Registros").count(self.records().count() as i64),
                Tab::new(self.href("/plan"), "Plan"),
            ],
        )
    }

    pub fn page(&self, body: impl ToHtml) -> Page {
        let question = &self.saved.plan.plan.input.question;
        let short = excerpt(question, TITLE);
        let whole = short == question.as_str();
        let page = page(short).crumb(HERE, "Investigaciones").origins(self.origins()).body(body);
        if whole { page } else { page.lead(question.as_str()) }
    }

    /// Where the results come from, with the last time each source was read.
    fn origins(&self) -> Vec<Origin> {
        let mut read: BTreeMap<&str, At> = BTreeMap::new();
        let all = self.told.iter().flat_map(|told| &told.observations);
        // A comparison comes from records that already name their source.
        for item in all.filter(|item| item.kind != Kind::Comparison) {
            let at = read.entry(&item.locator.source_id).or_insert(item.locator.retrieved_at);
            *at = item.locator.retrieved_at.max(*at);
        }
        // Looking a company up is reading its directories, which are here by name.
        if read.keys().any(|id| Directory::parse(id).is_some()) {
            read.remove("company-directory");
        }
        let origin = |(id, at): (&str, At)| {
            let (name, href) = words::source(id);
            let origin = Origin::new(name).at(at);
            if let Some(href) = href { origin.href(href) } else { origin }
        };
        read.into_iter().map(origin).take(SOURCES).collect()
    }

    /// What somebody has to know before reading the results.
    pub fn warnings(&self) -> Html {
        let Some(told) = &self.told else { return html! {} };
        let invented = told.observations.iter().any(|item| Draft::is_sample(item));
        html! {
            @if let Some(earlier) = self.earlier() {
                (ui::note(Tone::Info, "", html! {
                    "Esta consulta es del " (time::moment(earlier.run.created_at)) ". "
                    a href={ (HERE) "/" (self.saved.investigation_id) } { "Ver la última" }
                }))
            }
            @if invented { p { "Estos resultados son de ejemplo, inventados." } }
        }
    }
}
