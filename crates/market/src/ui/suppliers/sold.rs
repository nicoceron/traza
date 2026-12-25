//! Companies that already sold something to the State, with the contracts that say so.

use traza_kit::{Error, fmt, nit, text::excerpt, time};
use traza_web::{
    Html, Shared, html,
    ui::{self, Cell, Column, Tone, cell},
};

use super::{
    address::{Address, View},
    choose::Choosing,
};
use crate::{
    buyers::search::{Contracts, Search, key_of},
    companies::{
        Company, Directory, Many, describe_many, place_of,
        sellers::{Order, Seller, Sellers, contracts_of},
    },
    contracts::Contract,
    ui::{
        address::{place, since, topic},
        files,
        parts::{EXTRA, narrower, notice, page_of, sorting, step, within, worth},
    },
    unspsc::Class,
};

/// The answer in one paragraph.
pub fn summary(found: &Sellers, search: &Search) -> Html {
    let contracts: u64 = found.sellers.iter().map(|seller| seller.total.contracts).sum();
    let Some(most) = found.sellers.iter().max_by_key(|seller| seller.total.contracts) else {
        return html! {
            "Ninguna empresa firmó contratos de esto con el Estado " (since(search)) (place(search)) "."
        };
    };
    html! {
        (fmt::count(found.sellers.len() as u64, "empresa firmó ", "empresas firmaron "))
        (fmt::count(contracts, "contrato", "contratos")) " con el Estado "
        (since(search)) (place(search)) ". "
        @if found.sellers.len() > 1 && most.total.contracts > 1 {
            strong { (most.name) } " tiene más que las demás, " (fmt::int(most.total.contracts)) "."
        }
    }
}

pub async fn list(
    app: &Shared,
    address: &Address,
    search: &Search,
    found: &Sellers,
    classes: &traza_kit::Result<Vec<(Class, u64)>>,
    choosing: &Choosing,
) -> Html {
    if found.sellers.is_empty() {
        return nothing(address, search);
    }
    let (shown, page, pages) = page_of(&found.sellers, address.pagina);
    let (proof, known) = tokio::join!(proof(app, search, shown), known(app, shown));
    let read = known.as_ref().is_some_and(|known| known.failures.is_empty());
    let row = |seller: &Seller| {
        let known = known.as_ref().zip(seller.nit.as_ref());
        let known = known.and_then(|(known, nit)| known.companies.get(nit));
        let known = known.map(Vec::as_slice).unwrap_or_default();
        let mut cells = row(seller, known, proof.as_ref(), choosing);
        if choosing.verifies() {
            cells.push(cell(choosing.verify(known.first(), read)));
        }
        cells
    };
    let mut columns = vec![
        Column::new("Empresa"),
        Column::new("Lo último que vendió"),
        Column::num("Contratos"),
        Column::num("Valor"),
    ];
    if choosing.verifies() {
        columns.push(Column::fit(""));
    }
    html! {
        @if !found.evidence.complete {
            (notice(Tone::Warn, "La lista está incompleta", "Hay más proveedores de los que se pueden leer de una vez. Agrega una palabra, una categoría o un departamento."))
        }
        div.row.between {
            (narrower(search, classes))
            (sorting(address.order(), Order::ALL, Order::label))
        }
        (ui::table(columns).caption(address.order().caption()).rows(shown.iter().map(row)))
        (files::under(found.sellers.len(), page, pages))
        @if !read {
            p.muted { "Traza no pudo leer todos los directorios, así que esta lista no alcanza a decir qué empresas tienen el registro inactivo." }
        }
        @if found.people > 0 {
            p.muted {
                "Las personas naturales no aparecen en la lista. Firmaron "
                (fmt::count(found.people, "contrato", "contratos")) " de esto."
            }
        }
    }
}

/// The contracts of the suppliers in view, which say what they sold and to whom.
async fn proof(app: &Shared, search: &Search, shown: &[Seller]) -> Option<Contracts> {
    let (app, search, shown) = (app.clone(), search.clone(), shown.to_vec());
    let read = async move { contracts_of(&app, &search, &shown).await };
    let read = within(EXTRA, read).await;
    read.inspect_err(|error: &Error| tracing::warn!(%error, "contracts of sellers not read")).ok()
}

/// What the directories say about the suppliers in view.
async fn known(app: &Shared, shown: &[Seller]) -> Option<Many> {
    let nits: Vec<String> = shown.iter().filter_map(|seller| seller.nit.clone()).collect();
    let app = app.clone();
    let directories = [Directory::Registry, Directory::Suppliers];
    let read = async move { describe_many(&app, &nits, &directories).await };
    let read = within(EXTRA, read).await;
    read.inspect_err(|error: &Error| tracing::warn!(%error, "sellers not described")).ok()
}

fn row(
    seller: &Seller,
    known: &[Company],
    proof: Option<&Contracts>,
    choosing: &Choosing,
) -> Vec<Cell> {
    let company = known.first();
    let mine = |contract: &&Contract| contract.supplier.key().as_ref() == Some(&seller.key);
    let contracts: Vec<&Contract> =
        proof.iter().flat_map(|proof| &proof.contracts).filter(mine).collect();
    let mut seller = seller.clone();
    if proof.is_some_and(Contracts::complete) && !contracts.is_empty() {
        seller.count_from(contracts.iter().copied());
    }
    let mut buyers: Vec<String> = contracts.iter().map(|contract| key_of(contract)).collect();
    buyers.sort_unstable();
    buyers.dedup();
    let name = html! {
        @match &seller.nit {
            Some(nit) => a href={ "/suppliers/" (nit) } { (seller.name) },
            None => (seller.name),
        }
        @if let Some(nit) = &seller.nit { small { "NIT " (nit::display(nit)) } }
        @if seller.group { small { "Es una unión de varias empresas" } }
        @if let Some(place) = place_of(known) { small { (place) } }
        @if company.is_some_and(|company| company.active() == Some(false)) {
            small { strong { "Su registro no aparece activo" } }
        }
    };
    vec![
        cell(choosing.pick(company, &seller.name, name)),
        cell(latest(&seller, contracts.first().copied())),
        cell(html! {
            (fmt::int(seller.total.contracts))
            @if !buyers.is_empty() { small { (fmt::count(buyers.len() as u64, "entidad", "entidades")) } }
        }),
        cell(worth(&seller.total, false)),
    ]
}

fn latest(seller: &Seller, contract: Option<&Contract>) -> Html {
    html! {
        @if let Some(contract) = contract {
            (excerpt(&contract.object, 130))
            small {
                a href={ "/customers/" (step(&key_of(contract))) } { (contract.buyer.name) }
                @if let Some(day) = contract.signed { ", " (time::date(day)) }
            }
        } @else if let Some(day) = seller.last { (time::date(day)) }
    }
}

fn nothing(address: &Address, search: &Search) -> Html {
    let wide = Address { anios: Some(5), ..address.clone() };
    let country = Address { dep: None, ..address.clone() };
    let every = Address { familia: None, ..address.clone() };
    ui::empty(
        "Nadie le ha vendido esto al Estado",
        html! {
            "Ningún contrato firmado " (since(search)) (place(search)) " tiene esas palabras, " (topic(search))
            ". Prueba con una más general. Una empresa puede venderlo aunque nunca haya contratado con el Estado."
        },
        html! {
            @if search.department.is_some() { (ui::small_btn(&country.link(&[]), "Buscar en todo el país")) }
            @if search.class.is_some() && !address.text().is_empty() { (ui::small_btn(&every.link(&[]), "Buscar en todas las categorías")) }
            @if search.years < 5 { (ui::small_btn(&wide.link(&[]), "Buscar en los últimos cinco años")) }
            @if address.asked().is_some() { (ui::small_btn(&address.link(&[("vista", View::Named.as_str())]), "Buscar empresas con ese nombre")) }
        },
    )
}
