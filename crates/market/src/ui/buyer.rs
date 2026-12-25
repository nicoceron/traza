//! One buying unit: when it buys, from whom, for how much, and what it has announced.

use std::collections::BTreeMap;

use rust_decimal::{Decimal, prelude::ToPrimitive};
use traza_cases::buyer::{Observation, Phase};
use traza_kit::{Result, fmt, nit, text::excerpt, time};
use traza_net::Lake;
use traza_web::{
    Caller, Html, Out, Page, Path, Query, Routes, Shared, html,
    ui::{self, Cell, Column, Section, Tone, cell, chart::Chart, num},
};

use super::{
    address::{Address, Stage, since, topic},
    announced::{closing, open_now, source_link, starting},
    parts::{
        EXTRA, MAIN, amount, inside, notice, opening, page_of, seller, step, unread, unread_part,
        within,
    },
    save,
};
use crate::{
    buyers::{
        activity::families,
        announced::{self, Announced, Announcement},
        rhythm::{Month, Rhythm},
        search::{Contracts, Search, history},
    },
    contracts::{Contract, Party, Total, by},
    places, portal,
    unspsc::Class,
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/customers/{buyer}", page)
}

/// What the sources say about one unit.
struct Found {
    contracts: Result<Contracts>,
    processes: Result<Announced>,
    plans: Result<Announced>,
}

impl Found {
    async fn read(app: &Shared, search: &Search, key: &str) -> Self {
        let own = || (app.clone(), search.clone(), key.to_owned());
        let ((a, s, k), (b, t, l), (c, u, m)) = (own(), own(), own());
        let (contracts, processes, plans) = tokio::join!(
            within(MAIN, async move { history(a.get(), &s, &k).await }),
            within(EXTRA, async move { Ok(announced::processes(b.get(), &t).await?.only(&l)) }),
            within(EXTRA, async move { Ok(announced::plans(c.get(), &u).await?.only(&m)) }),
        );
        Self { contracts, processes, plans }
    }
}

async fn page(
    caller: Caller,
    Path(key): Path<String>,
    Query(address): Query<Address>,
) -> Out<Page> {
    caller.require("entity:read")?;
    let search = address.search()?;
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
    let saves = about && !contracts.contracts.is_empty();
    let open = found.processes.as_ref().ok().filter(|_| about);
    let mut page = new(name).lead(html! {
        (lead(contracts, &rhythm, &search))
        @if let Some(open) = open.and_then(|found| open_now(found.items.iter())) {
            " Tiene " a href="#procesos" { (open) } "."
        }
    });
    if saves {
        page = page.actions(ui::main_btn("#guardar", "Guardar como oportunidad"));
    }
    let title = format!("{} para {name}", opening(&topic(&search)));
    Ok(page.origins(origins(caller.get(), &found)).body(html! {
        (figures(contracts, &rhythm, &search))
        @if !contracts.complete() { (cut(contracts)) }
        div.split[saves] {
            div.stack {
                @if !about { (categories(&address, &key, contracts)) }
                (chart(contracts, &search))
                (table(&address, contracts))
                (suppliers(contracts))
                @if about {
                    (processes(&address, &found.processes))
                    (plans(&address, &found.plans))
                }
                div {
                    (left_out(contracts))
                    (ui::more("Quién es esta entidad", identity(&names, newest)))
                }
            }
            @if saves { aside { (save::form(&address, Stage::Buyers, Some(&key), &title)) } }
        }
    }))
}

fn origins(lake: &Lake, found: &Found) -> Vec<ui::Origin> {
    [
        found.contracts.as_ref().ok().map(|found| &found.evidence),
        found.processes.as_ref().ok().map(|found| &found.evidence),
        found.plans.as_ref().ok().map(|found| &found.evidence),
    ]
    .into_iter()
    .flatten()
    .map(|evidence| portal::origin(lake, evidence))
    .collect()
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

fn figures(contracts: &Contracts, rhythm: &Rhythm, search: &Search) -> Html {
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
    if let Some(next) = rhythm.next.filter(|_| !search.is_empty()) {
        rows.push((opening(&next.short()), "siguiente compra, según su ritmo".into()));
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

fn table(address: &Address, contracts: &Contracts) -> Html {
    if contracts.contracts.is_empty() {
        return html! {};
    }
    let picks = !address.q.is_empty() || address.familia.is_some();
    let (shown, page, pages) = page_of(&contracts.contracts, address.pagina);
    let columns = [
        Column::new("Qué contrató"),
        Column::fit("Firmado"),
        Column::new("Proveedor"),
        Column::num("Valor"),
    ];
    let rows = shown
        .iter()
        .enumerate()
        .map(|(index, contract)| row(contract, picks.then_some(index == 0 && page == 1)));
    html! {
        section id="contratos" {
            h2 { "Contratos" }
            @if picks { p.muted { "Marca los que quieres guardar como oportunidad." } }
            (ui::table(columns).label("Contratos").rows(rows))
            (ui::pager_for(page, pages))
        }
    }
}

/// `pick` tells whether the contract can be chosen and whether it starts chosen.
fn row(contract: &Contract, pick: Option<bool>) -> Vec<Cell> {
    let object = excerpt(&contract.object, 220);
    let id = Observation::id(Phase::Contracts.dataset(), &contract.row_id);
    vec![
        cell(html! {
            @match pick {
                Some(on) => (save::pick(&id, &object, on)),
                None => (object),
            }
            small { (source_link(contract.url.as_deref())) }
            @if contract.ends_before_it_starts() {
                small { "La fecha de fin que publica la fuente es anterior a la firma." }
            }
        }),
        cell(html! {
            @if let Some(day) = contract.signed { (time::date(day)) }
            @if let Some(status) = &contract.status { small { (opening(status)) } }
        }),
        cell(seller(&contract.supplier)),
        num(amount(contract.value)),
    ]
}

/// Who it buys from, largest value first.
fn suppliers(contracts: &Contracts) -> Html {
    let key = |party: &Party| party.key().unwrap_or_else(|| "persona".to_owned());
    let totals = by(&contracts.contracts, |contract| Some(key(&contract.supplier)));
    if totals.is_empty() {
        return html! {};
    }
    let party = |wanted: &str| {
        contracts.contracts.iter().map(|item| &item.supplier).find(|party| key(party) == wanted)
    };
    let longest = totals.iter().map(|(_, total)| total.value).max().unwrap_or_default();
    let rows: Vec<_> = totals
        .iter()
        .take(8)
        .filter_map(|(wanted, total)| {
            let party = party(wanted)?;
            let share = (total.value / longest.max(Decimal::ONE)).to_f64().unwrap_or(0.0) * 100.0;
            let name = if party.person { "Personas naturales".into() } else { party.name.clone() };
            let href = party.nit.as_ref().map(|nit| format!("/suppliers/{nit}"));
            let value = total.known().map_or_else(|| "Sin valor".into(), fmt::cop_short);
            Some((name, href, share, value))
        })
        .collect();
    html! {
        section {
            h2 { "A quién le compra" }
            (ui::figure_list(&rows))
            @if totals.len() > rows.len() {
                p.muted { "Y " (fmt::count((totals.len() - rows.len()) as u64, "proveedor más", "proveedores más")) " con menos valor." }
            }
        }
    }
}

fn processes(address: &Address, found: &Result<Announced>) -> Html {
    let columns = [Column::new("Qué pide"), Column::fit("Cierra"), Column::num("Precio base")];
    let row = |item: &Announcement| {
        vec![cell(announcement(item)), cell(closing(item)), num(amount(item.price))]
    };
    html! {
        section id="procesos" {
            h2 { "Procesos abiertos" }
            @match found {
                Err(error) => (unread_part(error, "los procesos de SECOP II")),
                Ok(found) if found.items.is_empty() => p {
                    "No tiene ninguno con esas palabras. Así estaba SECOP II el " (time::moment(found.evidence.fetched_at)) "."
                },
                Ok(found) => {
                    (ui::table(columns).label("Procesos abiertos").rows(found.items.iter().map(row)))
                    (ui::small_btn(&address.link("/customers", &[("etapa", Stage::Processes.as_str())]), "Elegir procesos para guardar"))
                }
            }
        }
    }
}

fn plans(address: &Address, found: &Result<Announced>) -> Html {
    let columns =
        [Column::new("Qué planea"), Column::fit("Empieza"), Column::num("Valor previsto")];
    let row = |item: &Announcement| {
        vec![cell(announcement(item)), cell(starting(item)), num(amount(item.price))]
    };
    html! {
        section id="planes" {
            h2 { "Planes de compra" }
            @match found {
                Err(error) => (unread_part(error, "los planes de compra de SECOP II")),
                Ok(found) if found.items.is_empty() => p {
                    "No aparece ningún plan futuro con esas palabras. Así estaba SECOP II el " (time::moment(found.evidence.fetched_at)) "."
                },
                Ok(found) => {
                    (ui::table(columns).label("Planes de compra").rows(found.items.iter().map(row)))
                    (ui::small_btn(&address.link("/customers", &[("etapa", Stage::Plans.as_str())]), "Elegir planes para guardar"))
                }
            }
        }
    }
}

fn announcement(item: &Announcement) -> Html {
    html! {
        (excerpt(&item.record.description, 220))
        small { (source_link(item.record.source_url.as_deref())) }
    }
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

/// Contracts that the totals leave out, with the reason.
fn left_out(contracts: &Contracts) -> Html {
    let count = contracts.not_bought.len() + contracts.undated.len();
    if count == 0 && contracts.repeated == 0 {
        return html! {};
    }
    let row = |contract: &Contract, reason: String| {
        vec![
            cell(html! {
                (excerpt(&contract.object, 160))
                small { (source_link(contract.url.as_deref())) }
            }),
            cell(reason),
            num(amount(contract.value)),
        ]
    };
    let dropped = contracts.not_bought.iter().map(|contract| {
        let status = contract.status.as_deref().map(inside).unwrap_or_default();
        row(contract, format!("Aparece como {status}"))
    });
    let undated = contracts.undated.iter().map(|item| row(item, "No trae fecha de firma".into()));
    let columns = [Column::new("Contrato"), Column::new("Por qué no cuenta"), Column::num("Valor")];
    ui::more(
        "Contratos que no se cuentan",
        html! {
            div.stack.tight {
                @if count > 0 { (ui::table(columns).label("Contratos que no se cuentan").rows(dropped.chain(undated))) }
                @if contracts.repeated > 0 {
                    p { "La fuente repite " (fmt::count(contracts.repeated as u64, "fila", "filas")) " de estos contratos. Cada contrato se cuenta una vez." }
                }
            }
        },
    )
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
