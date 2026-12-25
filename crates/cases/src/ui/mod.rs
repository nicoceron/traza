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
mod evidence;
mod history;
mod identity;
mod lifecycle;
mod list;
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
use traza_kit::{Result, text::excerpt};
use traza_web::{
    Caller, Html, Page, Response, Routes, ToHtml, html, redirect_with,
    ui::{self, Choice, Field, Origin, Section, Tab},
};

use crate::{
    Cases,
    work::{EvidenceKind, Kind, Revision},
};

pub(crate) fn routes() -> Routes {
    Routes::new()
        .merge(list::routes())
        .merge(assign::routes())
        .merge(start::routes())
        .merge(summary::routes())
        .merge(evidence::routes())
        .merge(tasks::routes())
        .merge(checks::routes())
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
            Kind::Relationship => {
                let open = content.checks.iter().filter(|check| !check.review.settled()).count();
                tabs.push(tab("verificaciones", "Verificaciones").count(open as i64));
                tabs.push(tab("relaciones", "Relaciones"));
            }
            Kind::Market => {}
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

pub fn href(case: &str, tab: &str) -> String {
    let slash = if tab.is_empty() || tab.starts_with(['#', '?']) { "" } else { "/" };
    format!("/cases/{case}{slash}{tab}")
}

/// Goes back to a tab after a change, saying what happened.
pub fn back(case: &str, tab: &str, message: &str) -> Response {
    redirect_with(href(case, tab), message)
}

pub(crate) fn people(people: &[Person], keep: impl Fn(&Person) -> bool) -> Vec<Choice> {
    people
        .iter()
        .filter(|person| person.principal_type != "internal_service" && keep(person))
        .map(|person| Choice::new(&person.principal_id, &person.name))
        .collect()
}
