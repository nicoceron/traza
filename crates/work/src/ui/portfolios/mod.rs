//! Portfolios: companies that somebody looks after together.

mod fill;
mod one;

use chrono::{NaiveDate, NaiveTime};
use traza_cases::ui::words::deadline;
use traza_db::{Names, Person};
use traza_kit::{At, Result, fmt};
use traza_web::{Caller, Html, Out, Page, Routes, html, ui};

use super::{listing, people};
use crate::{
    portfolio::{self, Content, Portfolio, Update},
    store::WRITE,
};

const NEW: &str = "/work/portafolios/nuevo";
/// Companies that a portfolio has room for.
const MOST: usize = 100;

pub fn routes() -> Routes {
    Routes::new()
        .page("/work/portafolios", list)
        .page(NEW, fill::new)
        .form(NEW, fill::create)
        .page("/work/portafolios/{portfolio}", one::one)
        .form("/work/portafolios/{portfolio}", one::rename)
        .form("/work/portafolios/{portfolio}/agregar", fill::add)
        .page("/work/portafolios/{portfolio}/{case}", one::member)
        .form("/work/portafolios/{portfolio}/{case}", one::save)
        .form("/work/portafolios/{portfolio}/{case}/quitar", one::remove)
}

fn place(id: &str) -> String {
    format!("/work/portafolios/{id}")
}

async fn list(caller: Caller) -> Out<Page> {
    let writes = caller.can(WRITE);
    let create = || html! { @if writes { (ui::main_btn(NEW, "Crear un portafolio")) } };
    Ok(caller.read(|tx| {
        let all = portfolio::all(tx)?;
        if all.is_empty() {
            return listing(tx, "Portafolios", ui::empty(
                "Agrupa las empresas que cuidas juntas",
                "Un portafolio dice quién responde por cada empresa y cuándo toca mirarla otra vez.",
                create(),
            ));
        }
        Ok(listing(tx, "Portafolios", table(&all, &tx.names()?))?.actions(create()))
    })?)
}

fn table(all: &[Portfolio], names: &Names) -> Html {
    let columns = ["Portafolio", "Empresas", "A cargo de", "Próxima revisión"];
    let table = ui::table(columns).label("Portafolios").rows(all.iter().map(|portfolio| {
        let content = &portfolio.content;
        let next = content.members.iter().filter_map(|member| member.next_review).min();
        vec![
            ui::cell(html! { a href=(place(&portfolio.portfolio_id)) { (content.title) } }),
            ui::cell(fmt::int(content.members.len() as i64)),
            ui::cell(names.of(&content.owner)),
            ui::cell(review_day(next)),
        ]
    }));
    html! { (table) }
}

fn review_day(at: Option<At>) -> Html {
    match at {
        Some(at) => deadline(at.local_date()),
        None => html! { span.muted { "Sin fecha" } },
    }
}

/// Fields that every company of a form shares.
fn terms(everybody: &[Person], owner: &str, relationship: &str, next: Option<At>) -> Html {
    html! {
        (ui::text("relationship", "Qué son para ustedes").value(relationship).max(160).suggest(["Proveedor", "Cliente", "Aliado", "Contratista"].map(String::from)))
        (ui::select("owner", "A cargo de", people(everybody)).value(owner))
        (ui::date("next_review", "Próxima revisión").optional().maybe(next.map(At::local_date)))
    }
}

/// The start of a day in Colombia.
fn morning(day: NaiveDate) -> At {
    At::new(day.and_time(NaiveTime::MIN).and_utc() + chrono::TimeDelta::hours(5))
}

fn count(portfolio: &Portfolio) -> String {
    fmt::count(portfolio.content.members.len() as i64, "empresa", "empresas")
}

/// Saves another version of a portfolio.
fn change(
    caller: &Caller,
    id: &str,
    version: i64,
    key: &traza_db::Key,
    edit: impl FnOnce(&mut Content) -> Result<()>,
) -> Result<Portfolio> {
    caller.write(|tx| {
        let mut content = portfolio::saved(tx, id)?.content;
        edit(&mut content)?;
        portfolio::update(tx, id, &Update { expected_version: version, content }, key)
    })
}
