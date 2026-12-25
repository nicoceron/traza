//! The contracts of a company: by year, by entity and one by one, with what is left apart.

use std::collections::BTreeMap;

use rust_decimal::{Decimal, prelude::ToPrimitive};
use traza_kit::{
    Result, fmt,
    text::{capital, excerpt},
    time,
};
use traza_web::{
    Html, Req, Shared, html,
    ui::{self, Cell, Column, Tone, cell, chart::Chart, num},
};

use super::{Address, Found, same_buyer};
use crate::{
    buyers::search::key_of,
    companies::{
        changes::{Change, changes as read_changes},
        delivered::Delivered,
    },
    contracts::{Contract, Total, by},
    places,
    ui::{
        announced::source_link,
        parts::{EXTRA, amount, inside, page_of, step, within},
    },
};

type Changes = BTreeMap<String, Vec<Change>>;

/// Entities that bought, with the largest value first.
pub fn buyers(found: &Delivered) -> Vec<(String, Total)> {
    by(&found.contracts, |contract| Some(key_of(contract)))
}

/// The contracts that the address asks for.
fn asked<'a>(found: &'a Delivered, address: &Address) -> Vec<&'a Contract> {
    let year = |contract: &Contract| {
        contract.signed.map(|day| chrono::Datelike::year(&day)) == address.anio
    };
    let entity = address.entidad.as_deref();
    let wanted = |contract: &&Contract| {
        (address.anio.is_none() || year(contract)) && same_buyer(contract, entity)
    };
    found.contracts.iter().filter(wanted).collect()
}

/// Extensions and additions of the contracts in view. The page can do without them.
pub async fn changes(app: &Shared, found: &Found, address: &Address) -> Result<Changes> {
    let Ok(found) = &found.delivered else { return Ok(Changes::new()) };
    let every = asked(found, address);
    let (shown, ..) = page_of(&every, address.pagina);
    let shown: Vec<Contract> = shown.iter().map(|contract| (*contract).clone()).collect();
    let app = app.clone();
    within(EXTRA, async move { read_changes(&app, &shown).await }).await
}

pub fn section(address: &Address, found: &Delivered, changes: &Result<Changes>) -> Html {
    if found.contracts.is_empty() {
        return html! {};
    }
    html! {
        (chart(found))
        (entities(address, found))
        section id="contratos" {
            h2 { "Contratos con el Estado" }
            @if found.cut() {
                (ui::note(Tone::Warn, "Aquí no están todos sus contratos", html! {
                    "Tiene más de los que se pueden leer uno por uno. La lista y las entidades salen de los "
                    (fmt::int(found.contracts.len() as u64)) " más recientes. Los totales por año sí los cuentan todos."
                }))
            }
            (table(address, found, changes))
        }
    }
}

/// Value by year. A year without contracts is a zero, because the whole period was read.
fn chart(found: &Delivered) -> Html {
    if found.years.values().filter(|total| total.priced > 0).count() < 2 {
        return html! {};
    }
    let period = found.procurement.period;
    let years = chrono::Datelike::year(&period.from)..chrono::Datelike::year(&period.until);
    let labels: Vec<String> = years.clone().map(|year| year.to_string()).collect();
    let values: Vec<Option<f64>> = years
        .map(|year| match found.years.get(&year) {
            None => Some(0.0),
            Some(total) => total.known().and_then(|value| value.to_f64()),
        })
        .collect();
    let format = |value: f64| fmt::cop_short(Decimal::from_f64_retain(value).unwrap_or_default());
    Chart {
        title: "Cuánto ha contratado cada año",
        note: "Valor de los contratos por su fecha de firma.",
        axis: "Año",
        format: &format,
    }
    .columns(&labels, &values)
}

/// Who bought from it. Each one keeps only its contracts below.
fn entities(address: &Address, found: &Delivered) -> Html {
    let totals = buyers(found);
    let longest = totals.iter().map(|(_, total)| total.value).max().unwrap_or_default();
    let name = |key: &str| {
        let mut contracts = found.contracts.iter();
        contracts
            .find(|contract| key_of(contract) == key)
            .map(|contract| contract.buyer.name.clone())
    };
    let rows: Vec<_> = totals
        .iter()
        .take(8)
        .filter_map(|(key, total)| {
            let share = (total.value / longest.max(Decimal::ONE)).to_f64().unwrap_or(0.0) * 100.0;
            let contracts = fmt::count(total.contracts, "contrato", "contratos");
            let value = match total.known() {
                Some(value) => format!("{}, {contracts}", fmt::cop_short(value)),
                None => contracts,
            };
            let href = Req::current().map(|req| req.with_param("entidad", Some(key)));
            Some((name(key)?, href.map(|href| format!("{href}#contratos")), share, value))
        })
        .collect();
    html! {
        section {
            h2 { "A qué entidades les vendió" }
            (ui::figure_list(&rows))
            @if totals.len() > rows.len() {
                p.muted { "Y " (fmt::count((totals.len() - rows.len()) as u64, "entidad más", "entidades más")) " con menos valor." }
            }
            @if address.entidad.is_some() {
                p { a href=(clear("entidad")) { "Volver a ver los contratos con todas" } }
            }
        }
    }
}

fn clear(name: &str) -> String {
    let href = Req::current().map(|req| req.with_param(name, None)).unwrap_or_default();
    format!("{href}#contratos")
}

fn table(address: &Address, found: &Delivered, changes: &Result<Changes>) -> Html {
    let every = asked(found, address);
    let (shown, page, pages) = page_of(&every, address.pagina);
    let columns = [
        Column::new("Qué vendió"),
        Column::new("Entidad"),
        Column::fit("Firmado"),
        Column::num("Valor"),
    ];
    let current = address.anio.map(|year| year.to_string());
    let labels: Vec<(String, u64)> =
        found.years.iter().rev().map(|(year, total)| (year.to_string(), total.contracts)).collect();
    let mut years = vec![(None, "Todos los años".to_owned())];
    years.extend(
        labels
            .iter()
            .map(|(year, count)| (Some(year.as_str()), format!("{year} ({})", fmt::int(*count)))),
    );
    let changes = changes.as_ref().ok();
    html! {
        @if labels.len() > 1 { (ui::chips("anio", current.as_deref(), &years)) }
        @if every.is_empty() {
            p { "No firmó contratos con esas condiciones. " a href=(clear("anio")) { "Ver todos los años" } }
        } @else {
            (ui::table(columns).label("Contratos con el Estado").rows(shown.iter().map(|contract| {
                row(contract, changes.and_then(|changes| changes.get(&contract.id)))
            })))
            (ui::pager_for(page, pages))
        }
    }
}

fn row(contract: &Contract, changes: Option<&Vec<Change>>) -> Vec<Cell> {
    vec![
        cell(html! {
            (excerpt(&contract.object, 220))
            small { (source_link(contract.url.as_deref())) }
            @for change in changes.into_iter().flatten() { small { (changed(change)) } }
            @if contract.ends_before_it_starts() {
                small { "La fecha de fin que publica la fuente es anterior a la firma." }
            }
        }),
        cell(entity(contract)),
        cell(html! {
            @if let Some(day) = contract.signed { (time::date(day)) }
            @if let Some(status) = &contract.status { small { (capital(status)) } }
        }),
        num(amount(contract.value)),
    ]
}

fn entity(contract: &Contract) -> Html {
    let place = places::located(contract.city.as_deref(), contract.department.as_deref());
    html! {
        a href={ "/customers/" (step(&key_of(contract))) } { (contract.buyer.name) }
        @if let Some(place) = place { small { (place) } }
    }
}

fn changed(change: &Change) -> String {
    let days = (change.days > 0).then(|| fmt::count(change.days, "día", "días"));
    let value = (change.value > Decimal::ZERO).then(|| fmt::cop(change.value));
    let what = match (days, value) {
        (Some(days), Some(value)) => format!("{days} más y {value} adicionales"),
        (Some(days), None) => format!("{days} más"),
        (None, Some(value)) => format!("{value} adicionales"),
        (None, None) => "un cambio que no toca plazo ni valor".into(),
    };
    match change.approved {
        Some(day) => format!("Modificado el {}, con {what}.", time::date(day)),
        None => format!("Tiene en trámite {what}."),
    }
}

/// Contracts that nobody can surely attribute, and the ones that are not purchases.
pub fn apart(found: &Delivered) -> Html {
    let elsewhere = found.elsewhere.as_ref();
    let other = elsewhere.map(|found| found.contracts.as_slice()).unwrap_or_default();
    let columns =
        [Column::new("Contrato"), Column::new("Por qué está aparte"), Column::num("Valor")];
    let doubtful = found
        .doubtful
        .iter()
        .map(|(link, contract)| loose(contract, link.label().to_owned()))
        .chain(other.iter().map(|contract| {
            loose(contract, "Lleva su NIT en una cuenta que no está registrada a su nombre".into())
        }));
    let more = elsewhere.is_ok_and(|found| !found.complete);
    html! {
        @if !found.doubtful.is_empty() || !other.is_empty() {
            section id="por-aclarar" {
                h2 { "Contratos por aclarar" }
                p.muted { "No están en los totales. Abre cada uno para saber si es de esta empresa." }
                (ui::table(columns).label("Contratos por aclarar").rows(doubtful))
                @if more { p.muted { "Hay más con su NIT en otras cuentas. Estos son los más recientes." } }
            }
        }
        (not_counted(found))
    }
}

fn loose(contract: &Contract, reason: String) -> Vec<Cell> {
    vec![
        cell(html! {
            (excerpt(&contract.object, 160))
            small {
                (contract.buyer.name)
                @if let Some(day) = contract.signed { ", " (time::date(day)) }
            }
            small { (source_link(contract.url.as_deref())) }
        }),
        cell(reason),
        num(amount(contract.value)),
    ]
}

fn not_counted(found: &Delivered) -> Html {
    let undated = found.undated();
    if found.not_bought.is_empty() && found.repeated == 0 && undated == 0 {
        return html! {};
    }
    let columns = [Column::new("Contrato"), Column::new("Por qué no cuenta"), Column::num("Valor")];
    let rows = found.not_bought.iter().map(|contract| {
        let status = contract.status.as_deref().map(inside).unwrap_or_default();
        loose(contract, format!("Aparece como {status}"))
    });
    ui::more(
        "Contratos que no se cuentan",
        html! {
            div.stack.tight {
                @if !found.not_bought.is_empty() { (ui::table(columns).label("Contratos que no se cuentan").rows(rows)) }
                @if undated > 0 {
                    p { (fmt::count(undated, "contrato no trae", "contratos no traen")) " fecha de firma, así que no se sabe de qué año " @if undated == 1 { "es" } @else { "son" } "." }
                }
                @if found.repeated > 0 {
                    p { "La fuente repite " (fmt::count(found.repeated as u64, "fila", "filas")) " de estos contratos. Cada contrato se cuenta una vez." }
                }
            }
        },
    )
}
