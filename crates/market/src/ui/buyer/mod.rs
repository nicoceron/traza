//! One buying unit: when it buys, from whom, for how much, how it treats whoever sells to it and
//! what it has announced.

mod coming;
mod contracts;
mod found;
mod habits;
mod open;

use std::collections::BTreeMap;

use rust_decimal::{Decimal, prelude::ToPrimitive};
use traza_access::{
    plan::{self, Product},
    ui::offer,
};
use traza_kit::{
    Result, fmt, nit,
    text::{capital, slug},
    time,
};
use traza_web::{
    Caller, Html, Out, Page, Path, Query, Response, Routes, Topic, follow, html,
    ui::{self, Section, Tone, chart::Chart},
};

use super::{
    address::{Address, Stage, since, topic},
    announced::open_now,
    files,
    parts::{notice, sourced, step, unread},
    save,
};
use crate::{
    buyers::{
        activity::families,
        rhythm::{Month, Rhythm},
        search::{Contracts, Search},
    },
    contracts::{Contract, Total},
    payments::{Invoices, Span},
    places,
    unspsc::Class,
};
use found::Found;

pub(super) fn routes() -> Routes {
    Routes::new()
        .open("/customers/{buyer}", page)
        .open("/customers/{buyer}/archivo", file)
        .open("/entidades/{body}", open::page)
        .open("/entidades/{body}/archivo", open::file)
}

/// What the address asks for. Without a plan, only the last twelve months.
fn asked(caller: &Caller, address: &Address) -> Result<(Search, bool)> {
    let mut search = address.search()?;
    let whole = plan::opens(caller, Product::Buyer);
    if !whole {
        search.years = 1;
    }
    Ok((search, whole))
}

/// Its contracts and what changed in them, as a file.
async fn file(
    caller: Caller,
    Path(key): Path<String>,
    Query(address): Query<Address>,
) -> Out<Response> {
    caller.require("entity:read")?;
    let (search, _) = asked(&caller, &address)?;
    Ok(sheet(&caller, &key, &address, &search).await?)
}

async fn sheet(caller: &Caller, key: &str, address: &Address, search: &Search) -> Result<Response> {
    let (contracts, after) = found::signed(&caller.app, search, key).await;
    let contracts = contracts?;
    // Only those that changed cannot be told without reading the changes.
    let after = if address.cambio.is_some() { Some(after?) } else { after.ok() };
    let names = contracts.buyer_names();
    let name = format!("contratos-{}", slug(names.first().map_or(key, String::as_str)));
    let rows = contracts::asked(address, &contracts, after.as_ref());
    let sheet = files::contracts(rows, after.as_ref());
    let read = after.iter().flat_map(|after| after.evidence());
    let read = std::iter::once(&contracts.evidence).chain(read);
    files::send(caller, address.formato, &name, sheet, read)
}

async fn page(
    caller: Caller,
    Path(key): Path<String>,
    Query(address): Query<Address>,
) -> Out<Page> {
    caller.require("entity:read")?;
    let (search, whole) = asked(&caller, &address)?;
    let about = !search.is_empty();
    let back =
        if about { format!("Quién compra {}", topic(&search)) } else { "Compradores".into() };
    let new = |title: &str| {
        Page::new(title, Section::Buyers).crumb(address.link("/customers", &[]), &back)
    };
    let found = Found::read(&caller.app, &search, &key).await;
    let contracts = match &found.contracts {
        Ok(contracts) => contracts,
        Err(error) => {
            return Ok(new("Entidad compradora").body(unread(error, "los contratos de SECOP II")));
        }
    };
    let Some(newest) = contracts.any() else {
        return Ok(new("Entidad compradora").body(nothing(&address, &search, &key)));
    };
    let names = contracts.buyer_names();
    let name = names.first().map_or("Entidad compradora", String::as_str);
    let rhythm = contracts.rhythm();
    let saves = about && !contracts.contracts.is_empty() && save::allowed();
    let open = found.processes.as_ref().and_then(|found| found.as_ref().ok());
    let lead = html! {
        (lead(contracts, &rhythm, &search))
        @if let Some(open) = open.and_then(|found| open_now(found.items.iter())) {
            " Tiene " a href="#procesos" { (open) } "."
        }
    };
    let page = new(name).lead(lead).actions(html! {
        @if saves { (ui::main_btn("#guardar", "Guardar como oportunidad")) }
        (follow(&caller, &Topic { kind: "body", key: &key, title: name }))
    });
    let title = format!("{} para {name}", capital(&topic(&search)));
    let habits = html! {
        (habits::payments(&caller.app, &key, newest.buyer.nit.as_deref(), &found.payments))
        div.cols {
            (habits::offers(&found.offers))
            (habits::after(&found.after, contracts, &search))
        }
    };
    let body = html! {
        (figures(contracts, &rhythm, &search, found.payments.as_ref().ok()))
        @if !contracts.complete() { (cut(contracts)) }
        @if !whole { (closed()) }
        div.split[saves] {
            div.stack.sections {
                @if !about { (habits) (categories(&address, &key, contracts)) }
                (chart(contracts, &search))
                (contracts::table(&address, contracts, found.after.as_ref().ok()))
                (contracts::suppliers(contracts))
                @if let Some(processes) = &found.processes { (coming::processes(&address, processes)) }
                @if let Some(plans) = &found.plans { (coming::plans(&address, plans)) }
                @if about { (habits) }
                div {
                    (contracts::left_out(contracts))
                    (ui::more("Quién es esta entidad", identity(&names, newest)))
                }
            }
            @if saves { aside { (save::form(&address, Stage::Buyers, Some(&key), &title)) } }
        }
    };
    Ok(sourced(page, caller.get(), found.evidence(), body))
}

/// What a plan adds to this page.
fn closed() -> Html {
    notice(
        Tone::Info,
        "Aquí están sus últimos 12 meses",
        html! {
            p { "Con un plan ves hasta cinco años, cada factura con sus fechas y cómo se compara con las demás entidades." }
            (offer())
        },
    )
}

fn lead(contracts: &Contracts, rhythm: &Rhythm, search: &Search) -> String {
    if search.is_empty() {
        return format!("Lo que esta entidad contrató {} en SECOP II.", since(search));
    }
    if contracts.contracts.is_empty() {
        return format!("No tiene contratos firmados de {} {}.", topic(search), since(search));
    }
    format!("{} {}", rhythm.sentence(), rhythm.outlook())
}

fn figures(
    contracts: &Contracts,
    rhythm: &Rhythm,
    search: &Search,
    payments: Option<&Invoices>,
) -> Html {
    let total = Total::of(&contracts.contracts);
    let last = contracts.contracts.first().and_then(|contract| contract.signed);
    let unpriced = match total.unpriced() {
        0 => "valor registrado".to_owned(),
        missing => format!(
            "valor registrado, sin contar {}",
            fmt::count(missing, "contrato que no lo trae", "contratos que no lo traen")
        ),
    };
    let mut rows = vec![
        (fmt::int(total.contracts), format!("contratos {}", since(search))),
        (total.known().map_or_else(|| "Sin dato".into(), fmt::cop_short), unpriced),
    ];
    if let Some(day) = last {
        rows.push((time::date(day), "último contrato".into()));
    }
    if let Some(days) = payments.and_then(|found| found.pace(Span::Last).half()) {
        let days = fmt::count(days, "día", "días");
        rows.push((days, "tarda en pagar la mitad de sus facturas".into()));
    }
    if let Some(next) = rhythm.next.filter(|_| !search.is_empty()) {
        rows.push((capital(&next.short()), "siguiente compra, según su ritmo".into()));
    }
    ui::figures(rows)
}

fn cut(contracts: &Contracts) -> Html {
    notice(
        Tone::Warn,
        "Esta página no tiene todos los contratos",
        html! {
            "Son los " (fmt::int(contracts.evidence.rows as u64)) " más recientes, y las cuentas son solo de ellos. Acorta el periodo o agrega una palabra para verlos todos."
        },
    )
}

/// Value by month, which lets anybody see the rhythm.
fn chart(contracts: &Contracts, search: &Search) -> Html {
    if contracts.contracts.iter().filter(|contract| contract.value.is_some()).count() < 2 {
        return html! {};
    }
    let mut months: BTreeMap<Month, Total> = BTreeMap::new();
    for contract in &contracts.contracts {
        if let Some(day) = contract.signed {
            months.entry(Month::of(day)).or_default().add(contract);
        }
    }
    let (first, today) = (Month::of(search.since()), Month::of(time::today()));
    let all: Vec<Month> = (0..=today.since(first)).map(|step| first.plus(step)).collect();
    let labels: Vec<String> = all.iter().map(|month| month.tick()).collect();
    let values: Vec<Option<f64>> = all
        .iter()
        .map(|month| match months.get(month) {
            None => Some(0.0),
            Some(total) => total.known().and_then(|value| value.to_f64()),
        })
        .collect();
    let format = |value: f64| fmt::cop_short(Decimal::from_f64_retain(value).unwrap_or_default());
    Chart {
        title: "Cuándo ha comprado",
        note: "Valor de los contratos firmados cada mes.",
        axis: "Mes",
        format: &format,
    }
    .columns(&labels, &values)
}

/// What it buys, when nobody asked for a product.
fn categories(address: &Address, key: &str, contracts: &Contracts) -> Html {
    let classes = contracts
        .contracts
        .iter()
        .filter_map(|contract| Some((Class::parse(contract.category.as_deref()?)?, 1)));
    let classes = families(classes);
    let most = classes.first().map_or(1, |(_, count)| *count).max(1) as f64;
    let rows: Vec<_> = classes
        .iter()
        .take(12)
        .map(|(class, count)| {
            let path = format!("/customers/{}", step(key));
            let href = address.link(&path, &[("familia", class.digits())]);
            let share = *count as f64 / most * 100.0;
            (class.name(), Some(href), share, fmt::count(*count, "contrato", "contratos"))
        })
        .collect();
    html! {
        @if !rows.is_empty() {
            section { h2 { "Qué compra" } (ui::figure_list(&rows)) }
        }
    }
}

fn identity(names: &[String], newest: &Contract) -> Html {
    let buyer = &newest.buyer;
    let text = |value: Option<String>| {
        html! { @match value { Some(value) => (value), None => span.muted { "La fuente no lo trae" } } }
    };
    let mut rows = vec![
        ("NIT", text(buyer.nit.as_deref().map(nit::display))),
        ("Cuenta en SECOP II", text(buyer.code.clone())),
        ("Ciudad", text(newest.city.as_deref().map(places::town))),
        ("Departamento", text(newest.department.as_deref().map(places::usual))),
    ];
    if names.len() > 1 {
        rows.push(("También aparece como", html! { (names[1..].join(", ")) }));
    }
    ui::facts_lines(rows)
}

fn nothing(address: &Address, search: &Search, key: &str) -> Html {
    let path = format!("/customers/{}", step(key));
    ui::empty(
        "No aparecen contratos de esta entidad",
        html! { "SECOP II no muestra contratos con esa búsqueda " (since(search)) ". Puede que haya comprado con otras palabras o con otra cuenta." },
        html! {
            @if !search.is_empty() { (ui::small_btn(&path, "Ver todo lo que contrata")) }
            (ui::small_btn(&address.link("/customers", &[]), "Volver a la lista"))
        },
    )
}
