//! Pages of the case workspace.
//!
//! [`Sheet`] is the frame every tab of a case shares, including the tabs that other slices
//! draw. Forms post to their own tab, change the case through [`Cases::edit`] or a command, and
//! come back with a short confirmation.

mod assign;
mod changes;
mod checks;
mod deal;
mod decision;
mod desk;
mod drafts;
mod escalation;
mod evidence;
mod history;
mod identity;
mod lifecycle;
mod list;
mod notes;
mod offboard;
mod policies;
mod queue;
mod relations;
mod search;
mod shortlist;
mod start;
mod summary;
mod tasks;
pub mod words;

pub use desk::Desk;
pub use lifecycle::lifecycle_tabs;
pub(crate) use search::Shelved;

use traza_db::{Names, Person, Tx};
use traza_kit::{Result, fmt, text::excerpt, time};
use traza_web::{
    Caller, Html, Page, Req, Response, Routes, ToHtml, html, redirect_with,
    ui::{self, Choice, Field, Origin, Section, Tab},
};

use crate::{
    Cases, WorkFilter,
    work::{EvidenceKind, Kind, Revision},
};

pub(crate) fn routes() -> Routes {
    Routes::new()
        .merge(list::routes())
        .merge(assign::routes())
        .merge(start::routes())
        .merge(summary::routes())
        .merge(notes::routes())
        .merge(evidence::routes())
        .merge(tasks::routes())
        .merge(checks::routes())
        .merge(escalation::routes())
        .merge(relations::routes())
        .merge(deal::routes())
        .merge(shortlist::routes())
        .merge(decision::routes())
        .merge(history::routes())
        .merge(queue::routes())
        .merge(policies::routes())
        .merge(lifecycle::routes())
        .merge(offboard::routes())
        .merge(desk::routes())
        .merge(drafts::routes())
        .merge(identity::routes())
        .merge(search::routes())
        .keeps(&[
            "/cases",
            "/cases/{case}",
            "/cases/{case}/decision",
            "/cases/{case}/evidencia",
            "/cases/{case}/historial",
            "/cases/{case}/historial/{revision}",
            "/cases/{case}/opportunity",
            "/cases/{case}/relaciones",
            "/cases/{case}/shortlist",
            "/cases/{case}/tareas",
            "/cases/{case}/verificaciones",
            "/identity",
            "/identity/{mapping}",
            "/policies",
            "/policies/{id}",
        ])
}

/// A case with everything its pages need around their own content.
pub struct Sheet {
    pub work: Revision,
    pub names: Names,
    pub people: Vec<Person>,
}

impl Sheet {
    pub fn open(tx: &Tx, case: &str, cases: &Cases) -> Result<Self> {
        Ok(Self { work: cases.get(tx, case, None)?, names: tx.names()?, people: tx.people()? })
    }

    pub fn load(caller: &Caller, case: &str) -> Result<Self> {
        caller.read(|tx| Self::open(tx, case, caller.get::<Cases>()))
    }

    /// Address of a tab. An empty name is the summary, and `#part` a place in it.
    pub fn href(&self, tab: &str) -> String {
        href(&self.work.case_id, tab)
    }

    /// The page of one tab.
    pub fn page(&self, body: impl ToHtml) -> Page {
        let work = &self.work;
        let origins = work.evidence.iter().filter(|item| item.kind != EvidenceKind::Policy);
        Page::new(work.title.as_str(), Section::Cases)
            .crumb("/cases", "Casos")
            .lead(work.content.scope.question.as_str())
            .origins(origins.take(8).map(|item| {
                let name = format!("{}, {}", item.kind.label(), excerpt(&item.title(), 70));
                Origin::new(name).href(self.href("evidencia")).at(item.observed_at)
            }))
            .body(html! { (ui::tabs("Partes del caso", &self.tabs())) (body) })
    }

    fn tabs(&self) -> Vec<Tab> {
        let work = &self.work;
        let content = &work.content;
        let tab = |name: &str, label: &str| Tab::new(self.href(name), label);
        let mut tabs = vec![tab("", "Resumen")];
        match work.kind {
            Kind::Opportunity => tabs.push(tab("opportunity", "Oportunidad")),
            Kind::Shortlist => tabs.push(tab("shortlist", "Proveedores")),
            Kind::Relationship | Kind::Market => {}
        }
        // Only an approval needs them, so the other cases show them once someone starts.
        let page = self.href("verificaciones");
        let here = Req::current().is_some_and(|req| req.path == page);
        let begun = !content.checks.is_empty() || !content.scope.policy_name.is_empty();
        if work.kind == Kind::Relationship || begun || here {
            let open = content.checks.iter().filter(|check| !check.review.settled()).count();
            tabs.push(Tab::new(page, "Verificaciones").count(open as i64));
        }
        if work.kind == Kind::Relationship {
            tabs.push(tab("relaciones", "Relaciones"));
        }
        tabs.push(tab("evidencia", "Evidencia").count(work.evidence.len() as i64));
        tabs.push(tab("documentos", "Documentos"));
        tabs.push(tab("tareas", "Tareas").count(content.open_tasks().count() as i64));
        tabs.push(tab("decision", "Decisión"));
        tabs.push(tab("informes", "Informes"));
        tabs.push(tab("historial", "Historial"));
        tabs
    }

    /// A form that changes this case. It carries the version the person is looking at, so two
    /// people never overwrite each other.
    pub fn form(&self, path: &str, body: impl ToHtml) -> Html {
        ui::form(&self.href(path), html! { (ui::hidden("revision", self.work.revision)) (body) })
    }

    /// Chooses someone of the workspace.
    pub fn person(&self, name: &str, label: &str) -> Field {
        ui::select(name, label, people(&self.people, |_| true))
    }
}

/// Cases offered to somebody who chooses one.
const OFFERED: usize = 50;

/// A case that somebody may choose.
pub struct Named {
    pub case_id: String,
    pub revision: i64,
    pub name: String,
}

/// The cases that a person may choose, the latest first. Two with the same title say when each
/// one changed.
pub fn offered(caller: &Caller) -> Result<Vec<Named>> {
    if !caller.can("case:read") {
        return Ok(Vec::new());
    }
    let cases = caller.get::<Cases>();
    let open = caller.read(|tx| cases.revisions(tx, &WorkFilter::default(), None, OFFERED))?.items;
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

pub fn href(case: &str, tab: &str) -> String {
    let slash = if tab.is_empty() || tab.starts_with(['#', '?']) { "" } else { "/" };
    format!("/cases/{case}{slash}{tab}")
}

/// Goes back to a tab after a change, saying what happened.
pub fn back(case: &str, tab: &str, message: &str) -> Response {
    redirect_with(href(case, tab), message)
}

/// The heading of a list right under the title of its page. It repeats what anyone sees, so
/// only a screen reader says it, also when a filter changes the list.
pub(crate) fn heading(shown: usize, more: bool, one: &str, many: &str) -> Html {
    html! { h2.sr data-say { @if more { "Más de " } (fmt::count(shown as i64, one, many)) } }
}

pub(crate) fn people(people: &[Person], keep: impl Fn(&Person) -> bool) -> Vec<Choice> {
    people
        .iter()
        .filter(|person| person.human() && keep(person))
        .map(|person| Choice::new(&person.principal_id, &person.name))
        .collect()
}
