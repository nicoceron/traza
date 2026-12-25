//! Pages of the work that repeats: what changed, the companies that are watched, reviews of
//! many at once and portfolios. Messages to other systems live next to the keys.

mod batches;
mod changes;
mod follows;
mod home;
mod messages;
mod new_batch;
mod panel;
mod portfolios;
mod review;
mod watches;
pub(crate) mod words;

use traza_db::{Person, Tx};
use traza_kit::Result;
use traza_web::{
    Html, Page, Routes, ToHtml, html,
    ui::{self, Choice, Section, Tab},
};

use crate::{change::history, follow, store::READ};

pub(crate) use changes::{Told, told};
pub use follows::Follows;
pub use home::pending;
pub use panel::panel;

pub fn routes() -> Routes {
    Routes::new()
        .merge(home::routes())
        .merge(follows::routes())
        .merge(changes::routes())
        .merge(watches::routes())
        .merge(new_batch::routes())
        .merge(batches::routes())
        .merge(portfolios::routes())
        .merge(messages::routes())
        .keeps(&[
            "/changes/{change}",
            "/work/cambios?ver=todos",
            "/work/lotes",
            "/work/lotes/{batch}",
            "/work/lotes/{batch}/descargar",
            "/work/novedades?ver=equipo",
            "/work/portafolios",
            "/work/portafolios/{portfolio}",
            "/work/seguimientos",
            "/work/seguimientos/{watch}",
            "/work/siguiendo?ver=equipo",
            "/work/siguiendo/{thing}",
        ])
}

/// One of the lists of this part, with the others at hand.
fn listing(tx: &Tx, title: &str, body: impl ToHtml) -> Result<Page> {
    let mut tabs = vec![
        Tab::new("/work", "Resumen"),
        Tab::new(follow::NEWS, "Novedades"),
        Tab::new(follow::HERE, follows::title()),
    ];
    if tx.can(READ) {
        tabs.extend([
            Tab::new(CHANGES.0, CHANGES.1).count(history::waiting(tx)?),
            Tab::new(WATCHES.0, WATCHES.1),
            Tab::new(BATCHES.0, BATCHES.1),
            Tab::new(PORTFOLIOS.0, PORTFOLIOS.1),
        ]);
    }
    Ok(Page::new(title, Section::Work)
        .body(html! { (ui::tabs("Partes del seguimiento", &tabs)) (body) }))
}

/// A page inside one of those lists.
fn inner(title: impl Into<String>, list: (&str, &str)) -> Page {
    Page::new(title, Section::Work).crumb("/work", "Seguimiento").crumb(list.0, list.1)
}

const CHANGES: (&str, &str) = ("/work/cambios", "Cambios");
const WATCHES: (&str, &str) = ("/work/seguimientos", "Empresas vigiladas");
const BATCHES: (&str, &str) = ("/work/lotes", "Revisiones");
const PORTFOLIOS: (&str, &str) = ("/work/portafolios", "Portafolios");

/// People who can answer for something.
fn people(people: &[Person]) -> Vec<Choice> {
    let people = people.iter().filter(|person| person.human());
    people.map(|person| Choice::new(&person.principal_id, &person.name)).collect()
}

/// A form with one button.
fn button(action: &str, fields: impl ToHtml, text: &str, class: &str) -> Html {
    ui::form(action, html! { (fields) button class={ "btn " (class) } type="submit" { (text) } })
}
