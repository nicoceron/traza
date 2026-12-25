//! One contract from its signature on: what changed, what was paid and until when it is insured.

mod save;
mod tables;

use chrono::NaiveDate;
use http::StatusCode;
use rust_decimal::Decimal;
use traza_access::plan::{self, Product};
use traza_kit::{
    Result, fmt,
    text::{capital, excerpt},
    time,
};
use traza_net::Evidence;
use traza_web::{
    App, Caller, Html, Out, Page, Path, Routes, Shared, Topic, follow, html,
    ui::{self, Section, Tone},
};

use super::{
    announced::source_link,
    parts::{EXTRA, MAIN, notice, outside, seller, sourced, step, unread, unread_all, within},
};
use crate::{
    buyers::search::key_of,
    contracts::Contract,
    life::{self, About, Change, Delivery, Fine, Guarantee, One, Parts, Pause, Stop, stops},
    payments::{Invoices, of_contract},
    portal,
};

/// Longest description that still reads as a title.
const TITLE: usize = 140;

pub(super) fn routes() -> Routes {
    Routes::new().page("/contratos/{id}", page).form("/contratos/{id}/caso", save::keep)
}

/// Address of the page of a contract.
pub fn href(id: &str) -> String {
    format!("/contratos/{}", step(id))
}

/// A contract as its body calls it, with the way to its page.
pub fn named(id: Option<&str>, reference: Option<&str>) -> Html {
    let name = reference.or(id).unwrap_or("Contrato sin número");
    html! { @match id { Some(id) => a href=(href(id)) { (name) }, None => (name) } }
}

/// The way from a contract in a list to what happened after its signature, unless it is with a
/// person.
pub fn beyond(contract: &Contract) -> Html {
    html! {
        span.links {
            @if !contract.supplier.person { a href=(href(&contract.id)) { "Pagos y cambios" } }
            span { (source_link(contract.url.as_deref())) }
        }
    }
}

/// `Modificado el 3 mar 2026, con 30 días más.`
pub fn changed(change: &Change) -> String {
    let what = change.brief().unwrap_or_else(|| "un cambio que no toca plazo ni valor".into());
    match change.approved {
        Some(day) => format!("Modificado el {}, con {what}.", time::date(day)),
        None => format!("Tiene en trámite {what}."),
    }
}

/// `Suspendido desde el 8 sep 2025 hasta el 6 oct 2025.`
pub fn stopped(stop: &Stop) -> String {
    let from = time::date(stop.from);
    match stop.until {
        Some(until) => format!("Estuvo suspendido del {from} al {}.", time::date(until)),
        None => format!("Está suspendido desde el {from}."),
    }
}

/// What the other tables say. Each one that does not answer is only missed.
struct Found {
    changes: Result<About<Change>>,
    pauses: Result<About<Pause>>,
    guarantees: Result<About<Guarantee>>,
    deliveries: Result<About<Delivery>>,
    fines: Result<About<Fine>>,
    invoices: Result<Invoices>,
}

impl Found {
    async fn read(app: &Shared, id: &str) -> Self {
        let ids = [id.to_owned()];
        macro_rules! ask {
            ($read:path) => {{
                let (app, ids) = (app.clone(), ids.clone());
                within(EXTRA, async move { $read(&app, &ids).await })
            }};
        }
        let (own, contract) = (app.clone(), id.to_owned());
        let (changes, pauses, guarantees, deliveries, fines, invoices) = tokio::join!(
            ask!(life::changes),
            ask!(life::pauses),
            ask!(life::guarantees),
            ask!(life::progress),
            ask!(life::fines),
            within(EXTRA, async move { of_contract(&own, &contract).await }),
        );
        Self { changes, pauses, guarantees, deliveries, fines, invoices }
    }

    fn parts<'a>(&'a self, id: &str) -> Parts<'a> {
        fn of<'a, T>(found: &'a Result<About<T>>, id: &str) -> &'a [T] {
            found.as_ref().map(|found| found.get(id)).unwrap_or_default()
        }
        Parts {
            changes: of(&self.changes, id),
            pauses: of(&self.pauses, id),
            guarantees: of(&self.guarantees, id),
            deliveries: of(&self.deliveries, id),
            fines: of(&self.fines, id),
        }
    }

    fn missing(&self) -> Html {
        let failed = [
            ("las modificaciones de este contrato", self.changes.as_ref().err()),
            ("sus suspensiones", self.pauses.as_ref().err()),
            ("sus garantías", self.guarantees.as_ref().err()),
            ("sus entregas", self.deliveries.as_ref().err()),
            ("sus multas", self.fines.as_ref().err()),
            ("sus pagos", self.invoices.as_ref().err()),
        ];
        let failed: Vec<_> =
            failed.into_iter().filter_map(|(what, error)| Some((what, error?))).collect();
        unread_all(&failed)
    }

    fn evidence(&self) -> impl Iterator<Item = &Evidence> {
        fn of<T>(found: &Result<About<T>>) -> impl Iterator<Item = &Evidence> {
            found.iter().flat_map(|found| &found.evidence)
        }
        of(&self.changes)
            .chain(of(&self.pauses))
            .chain(of(&self.guarantees))
            .chain(of(&self.deliveries))
            .chain(of(&self.fines))
            .chain(self.invoices.iter().map(|found| &found.evidence))
    }
}

/// The number as SECOP II writes it, for whoever typed it in another way.
fn number(typed: &str) -> String {
    typed.trim().to_uppercase()
}

async fn read(app: &Shared, id: &str) -> Result<Option<One>> {
    let (app, id) = (app.clone(), id.to_owned());
    within(MAIN, async move { life::one(&app, &id).await }).await
}

async fn page(caller: Caller, Path(typed): Path<String>) -> Out<Page> {
    caller.require("entity:read")?;
    let id = number(&typed);
    let new = |title: String| Page::new(title, Section::Buyers).crumb("/customers", "Compradores");
    let one = match read(&caller.app, &id).await {
        Ok(Some(one)) => one,
        Ok(None) => {
            let page = new("Ese contrato no aparece".into()).body(absent(&id));
            return Ok(page.status(StatusCode::NOT_FOUND));
        }
        Err(error) => {
            let page = new(format!("Contrato {id}"));
            return Ok(page.body(unread(&error, "los contratos de SECOP II")));
        }
    };
    let contract = &one.contract;
    let place = format!("/customers/{}", step(&key_of(contract)));
    if contract.supplier.person {
        let page = new("Contrato con una persona".into()).crumb(place, &*contract.buyer.name);
        return Ok(sourced(page, caller.get(), [&one.evidence], closed(&one)));
    }
    let title = excerpt(one.facts.object.as_deref().unwrap_or(&contract.object), TITLE);
    let title = if title.is_empty() { format!("Contrato {id}") } else { title };
    let button = follow(&caller, &Topic { kind: "contract", key: &id, title: &title });
    let page = new(title).crumb(place, &*contract.buyer.name).lead(lead(&one)).actions(button);
    if !plan::opens(&caller, Product::Contract) {
        return Ok(sourced(page, caller.get(), [&one.evidence], short(&one)));
    }
    let found = Found::read(&caller.app, &id).await;
    let parts = found.parts(&id);
    let body = html! {
        (figures(&one, &parts))
        (save::orders(&caller, &one)?)
        (found.missing())
        div.split {
            div.stack.sections {
                (tables::story(&life::story(&one, &parts)))
                @if let Ok(invoices) = &found.invoices { (tables::payments(invoices)) }
                (tables::guarantees(parts.guarantees))
                (tables::deliveries(parts.deliveries))
            }
            aside { (tables::facts(&one)) }
        }
    };
    let evidence = std::iter::once(&one.evidence).chain(found.evidence());
    Ok(sourced(page, caller.get(), evidence, body))
}

/// What anybody sees, with the way to the rest.
fn short(one: &One) -> Html {
    html! {
        (figures(one, &Parts::default()))
        (notice(Tone::Info, "Lo que pasó después de la firma viene con un plan", html! {
            p { "Pagos con sus fechas, prórrogas, adiciones, suspensiones, garantías y entregas." }
            div.row { (ui::small_btn("/planes", "Ver los planes")) }
        }))
        (tables::facts(one))
    }
}

fn lead(one: &One) -> Html {
    let contract = &one.contract;
    let reference = one.facts.reference.as_deref().unwrap_or(&contract.id);
    html! {
        "Contrato " (reference) " de "
        a href={ "/customers/" (step(&key_of(contract))) } { (contract.buyer.name) }
        " con " (seller(&contract.supplier))
        @if let Some(day) = contract.signed { ", firmado el " (time::date(day)) }
        "."
    }
}

fn figures(one: &One, parts: &Parts) -> Html {
    let contract = &one.contract;
    let mut rows = vec![(
        contract.value.map_or_else(|| "Sin dato".into(), fmt::cop_short),
        "valor del contrato".to_owned(),
    )];
    if let Some(paid) = contract.paid {
        let share = contract.value.filter(|value| !value.is_zero());
        let share = share.map(|value| paid / value * Decimal::ONE_HUNDRED);
        let label = share.map_or_else(
            || "pagado".into(),
            |share| format!("pagado, el {} % del valor", fmt::dec(share, 0)),
        );
        rows.push((fmt::cop_short(paid), label));
    }
    let approved = parts.changes.iter().filter(|change| change.approved.is_some());
    let days: i64 = approved.map(|change| change.days.max(0)).sum();
    let days = days.max(contract.row.integer("dias_adicionados").unwrap_or_default());
    if days > 0 {
        rows.push((fmt::count(days, "día", "días"), "de plazo añadido".into()));
    }
    if let Some(open) = stops(parts.pauses).last().filter(|stop| stop.until.is_none()) {
        rows.push(("Suspendido".into(), format!("desde el {}", time::date(open.from))));
    } else if let Some(ends) = contract.ends {
        let over = ends < time::today();
        rows.push((time::date(ends), if over { "terminó" } else { "termina" }.into()));
    }
    ui::figures(rows)
}

fn absent(id: &str) -> Html {
    ui::empty(
        "SECOP II no publica un contrato con ese número",
        html! {
            "Buscaste " (id) ". Los contratos de SECOP II empiezan por CO1.PCCNTR. Los de SECOP I y la Tienda Virtual no están aquí."
        },
        ui::small_btn("/customers", "Buscar por entidad"),
    )
}

/// Contracts with people are not opened here.
fn closed(one: &One) -> Html {
    html! {
        p { "Traza no muestra contratos con personas naturales ni con proveedores que no se sabe si son empresas." }
        @if let Some(url) = &one.contract.url { p { (outside(url, "Abrirlo en SECOP II")) } }
    }
}

/// A day of the calendar, for the lists that have no hours.
fn day(on: NaiveDate) -> Html {
    html! { time datetime=(on) { (time::date(on)) } }
}

/// What the lists of contracts say about one, under its description.
pub fn notes(changes: &[Change], stops: &[Stop]) -> Html {
    html! {
        @for change in changes { small { (changed(change)) } }
        @for stop in stops { small { (stopped(stop)) } }
    }
}

/// Whether a text is the number of a contract of SECOP II.
pub fn is_number(text: &str) -> bool {
    let text = text.trim().to_uppercase();
    text.strip_prefix("CO1.PCCNTR.")
        .is_some_and(|rest| !rest.is_empty() && rest.bytes().all(|b| b.is_ascii_digit()))
}

/// Whether the stored contracts have this one, for the search box, which never asks a source.
pub fn stored(app: &App, id: &str) -> Result<Option<(String, String)>> {
    let Some(table) = portal::small(app, portal::CONTRACTS)? else { return Ok(None) };
    let select = traza_net::Select::from(portal::CONTRACTS)
        .columns(crate::contracts::COLUMNS)
        .filter(traza_net::lake::eq("id_contrato", &*number(id)))
        .limit(1);
    let row = table.select(&select)?;
    let contract = row.rows.first().and_then(Contract::read);
    let contract = contract.filter(|contract| !contract.supplier.person);
    Ok(contract.map(|one| (capital(&excerpt(&one.object, 90)), one.buyer.name)))
}
