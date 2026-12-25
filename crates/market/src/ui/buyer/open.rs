//! The page that anybody can open about a public body. Its first line answers what people ask before
//! they sell to it, and the rest shows what it buys. Everybody reads the same twelve months.

use http::StatusCode;
use traza_access::plan::{self, Product};
use traza_kit::{Error, fmt};
use traza_web::{
    App, Caller, Html, Out, Page, Path, Query, Req, Response, Topic,
    axum::response::IntoResponse,
    follow, html, moved, redirect,
    ui::{self, Section},
};

use super::{Address, closed, contracts, figures, found::Found, habits, identity, sheet};
use crate::{
    buyers::{
        search::{Contracts, Search},
        unit::{Unit, unit},
    },
    called::{called, written},
    contracts::Total,
    payments::{self, Pace, Span},
    ui::{
        front,
        parts::{MAIN, sourced, unread, within},
        payments::{answer, beside, method, road, unpaid},
    },
};

/// Bodies of the same department that the page names.
const NEAR: usize = 6;

fn missing() -> Error {
    Error::missing("BUYER_NOT_FOUND", "Ninguna entidad de SECOP II tiene esa dirección.")
}

/// What every visitor may read of a body, whoever they are.
fn twelve_months() -> Search {
    Search { years: 1, ..Search::default() }
}

pub async fn page(
    caller: Caller,
    Path(last): Path<String>,
    Query(address): Query<Address>,
) -> Out<Response> {
    caller.require("entity:read")?;
    let key = front::account(&last).ok_or_else(missing)?;
    let req = Req::current().ok_or_else(|| Error::internal("request context missing"))?;
    // A search has more pages than this one, and they know what it is about.
    if !address.search()?.is_empty() {
        return Ok(redirect(format!("/customers/{key}?{}", req.query)));
    }
    let (app, own) = (caller.app.clone(), key.to_owned());
    let search = twelve_months();
    let (unit, found) = tokio::join!(
        within(MAIN, async move { unit(&app, &own).await }),
        Found::read(&caller.app, &search, key),
    );
    let page = |title: String| Page::new(title, Section::Buyers).crumb("/entidades", "Entidades");
    let (unit, contracts) = match (unit, &found.contracts) {
        (Ok(Some(unit)), Ok(contracts)) => (unit, contracts),
        (Ok(None), _) => return Err(missing().into()),
        (Err(error), _) => return Ok(silent(page("Entidad pública".into()), &error)),
        (Ok(Some(unit)), Err(error)) => return Ok(silent(page(written(&unit.names[0])), error)),
    };
    let name = unit.names[0].as_str();
    let place = front::address(key, name).ok_or_else(missing)?;
    if req.path != place {
        let query = if req.query.is_empty() { String::new() } else { format!("?{}", req.query) };
        return Ok(moved(place + &query));
    }
    let who = called(name);
    let pace = found.payments.as_ref().ok().map(|found| found.pace(Span::Last));
    let answer = pace.as_ref().and_then(|pace| answer(pace, &who));
    let title = match answer {
        Some(_) => format!("¿Cuánto tarda en pagar {who}?"),
        None => format!("Qué compra {who}"),
    };
    let mut page = page(title)
        .actions(follow(&caller, &Topic { kind: "body", key, title: name }))
        .lead(answer.clone().unwrap_or_else(|| bought(contracts)));
    // Search engines keep the pages that answer the question. One that could not read its sources
    // says so, and they come back later.
    if let Some(pace) = pace.as_ref().filter(|_| answer.is_some()) {
        page = page.description(brief(pace, &who)).canonical(place);
    } else if found.payments.is_err() {
        page = page.status(StatusCode::SERVICE_UNAVAILABLE);
    }
    let known = pace.as_ref().filter(|_| answer.is_some());
    let body = body(&caller, &address, key, &unit, &found, contracts, known);
    let evidence = std::iter::once(&unit.evidence).chain(found.evidence());
    Ok(sourced(page, caller.get(), evidence, body).into_response())
}

/// Its contracts of those twelve months as a file.
pub async fn file(
    caller: Caller,
    Path(last): Path<String>,
    Query(address): Query<Address>,
) -> Out<Response> {
    caller.require("entity:read")?;
    let key = front::account(&last).ok_or_else(missing)?;
    Ok(sheet(&caller, key, &address, &twelve_months()).await?)
}

/// The page of a body whose sources did not answer.
fn silent(page: Page, error: &Error) -> Response {
    let body = unread(error, "los contratos de SECOP II");
    page.status(StatusCode::SERVICE_UNAVAILABLE).body(body).into_response()
}

fn body(
    caller: &Caller,
    address: &Address,
    key: &str,
    unit: &Unit,
    found: &Found,
    contracts: &Contracts,
    known: Option<&Pace>,
) -> Html {
    let whole = plan::opens(caller, Product::Buyer);
    let search = twelve_months();
    let newest = contracts.any();
    let nit = newest.and_then(|contract| contract.buyer.nit.as_deref());
    html! {
        @if let Some(pace) = known { (roads(&caller.app, key, pace)) }
        @if whole {
            p { a href={ "/customers/" (key) } { "Ver todo lo que Traza sabe de esta entidad" } }
        } @else { (closed()) }
        @if !contracts.contracts.is_empty() { (figures(contracts, &contracts.rhythm(), &search, None)) }
        div.stack.sections {
            @if known.is_none() { (habits::payments(&caller.app, key, nit, &found.payments)) }
            div.cols {
                (habits::offers(&found.offers))
                (habits::after(&found.after, contracts, &search))
            }
            (super::categories(address, key, contracts))
            (super::chart(contracts, &search))
            (contracts::table(address, contracts, found.after.as_ref().ok()))
            (contracts::suppliers(contracts))
            (near(&caller.app, key, unit))
            div {
                @if known.is_some() { (ui::more("Cómo se cuentan los días", method())) }
                (contracts::left_out(contracts))
                @if let Some(newest) = newest {
                    (ui::more("Quién es esta entidad", identity(&unit.names, newest)))
                }
            }
        }
    }
}

/// The answer drawn, with what the sentence at the top leaves out.
fn roads(app: &App, key: &str, pace: &Pace) -> Html {
    let board = payments::board(app).ok().flatten();
    let beside = board.and_then(|board| beside(&board, key));
    html! {
        section id="pagos" {
            h2.sr { "Días de espera" }
            (road(pace))
            @if let Some(unpaid) = unpaid(pace) { p { (unpaid) } }
            @if let Some(beside) = beside {
                p { (beside) " " a href="/customers/pagos" { "Compararla con las demás" } }
            }
        }
    }
}

fn bought(contracts: &Contracts) -> String {
    let total = Total::of(&contracts.contracts);
    let since = "en los últimos 12 meses en SECOP II";
    match (total.contracts, total.known()) {
        (0, _) => format!("No firmó contratos {since}."),
        (count, None) => format!("Firmó {} {since}.", fmt::count(count, "contrato", "contratos")),
        (count, Some(value)) => format!(
            "Firmó {} por {} {since}.",
            fmt::count(count, "contrato", "contratos"),
            fmt::cop_short(value)
        ),
    }
}

/// What a search engine shows under the title.
fn brief(pace: &Pace, who: &str) -> String {
    let half = pace.half().map(|days| fmt::count(days, "día", "días")).unwrap_or_default();
    format!(
        "En los últimos 12 meses {who} pagó la mitad de sus facturas en {half} o menos. Mira qué compra, cuántas ofertas recibe y qué pasa con sus contratos."
    )
}

/// Other bodies of its department, the ones that pay most invoices first.
fn near(app: &App, key: &str, unit: &Unit) -> Html {
    let Ok(Some(board)) = payments::board(app) else { return html! {} };
    let own = board.entries.iter().find(|entry| entry.key == key);
    let department = own.and_then(|entry| entry.department.clone()).or(unit.department.clone());
    let Some(department) = department else { return html! {} };
    let mut others: Vec<_> = board
        .entries
        .iter()
        .filter(|entry| entry.key != key && entry.department.as_ref() == Some(&department))
        .collect();
    others.sort_by_key(|entry| std::cmp::Reverse(entry.pace.paid()));
    html! {
        @if !others.is_empty() {
            section {
                h2 { "Otras entidades de " (department) }
                ul.links.list {
                    @for entry in others.iter().take(NEAR) {
                        li { a href=(front::href(&entry.key, &entry.name)) { (written(&entry.name)) } }
                    }
                }
            }
        }
    }
}
