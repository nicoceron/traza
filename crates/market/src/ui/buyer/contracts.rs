//! The contracts of a buying unit one by one, who signed them and which ones do not count.

use rust_decimal::{Decimal, prelude::ToPrimitive};
use traza_cases::buyer::{Observation, Phase};
use traza_kit::{
    fmt,
    text::{capital, excerpt},
    time,
};
use traza_web::{
    Html, Req, html,
    ui::{self, Cell, Column, cell, num},
};

use crate::{
    buyers::search::Contracts,
    contracts::{Contract, Party, by},
    life::{After, Shift},
    ui::{
        address::Address,
        announced::source_link,
        contract::{beyond, notes},
        files,
        parts::{amount, inside, page_of, seller},
        save,
    },
};

/// Those that the address asks for: all of them, or the ones that changed in one way.
pub fn asked<'a>(
    address: &Address,
    contracts: &'a Contracts,
    after: Option<&After>,
) -> Vec<&'a Contract> {
    let wanted = |contract: &&Contract| {
        address.cambio.zip(after).is_none_or(|(shift, after)| after.has(contract, shift))
    };
    contracts.contracts.iter().filter(wanted).collect()
}

pub fn table(address: &Address, contracts: &Contracts, after: Option<&After>) -> Html {
    if contracts.contracts.is_empty() {
        return html! {};
    }
    let items = asked(address, contracts, after);
    // When nobody could read what changed, these are all of them.
    let shift = address.cambio.filter(|_| after.is_some());
    let picks = save::allowed() && (!address.q.is_empty() || address.familia.is_some());
    let (shown, page, pages) = page_of(&items, address.pagina);
    let columns = [
        Column::new("Qué contrató"),
        Column::fit("Firmado"),
        Column::new("Proveedor"),
        Column::num("Valor"),
    ];
    let rows = shown
        .iter()
        .enumerate()
        .map(|(index, contract)| row(contract, after, picks.then_some(index == 0 && page == 1)));
    let heading = match shift {
        None => "Contratos",
        Some(Shift::Longer) => "Contratos con más plazo",
        Some(Shift::Dearer) => "Contratos con más dinero",
        Some(Shift::Stopped) => "Contratos que se suspendieron",
    };
    let every = Req::current().map(|req| req.with_param("cambio", None)).unwrap_or_default();
    html! {
        section id="contratos" {
            h2 { (heading) }
            @if shift.is_some() {
                p { a href={ (every) "#contratos" } { "Volver a ver todos los contratos" } }
            }
            @if picks { p.muted { "Marca los que quieres guardar como oportunidad." } }
            (ui::table(columns).label("Contratos").rows(rows))
            (files::under(items.len(), page, pages))
        }
    }
}

/// `pick` tells whether the contract can be chosen and whether it starts chosen.
fn row(contract: &Contract, after: Option<&After>, pick: Option<bool>) -> Vec<Cell> {
    let object = excerpt(&contract.object, 220);
    let id = Observation::id(Phase::Contracts.dataset(), &contract.row_id);
    vec![
        cell(html! {
            @match pick {
                Some(on) => (save::pick(&id, &object, on)),
                None => (object),
            }
            small { (beyond(contract)) }
            @if let Some(after) = after { (notes(after.changes(contract), &after.stops(contract))) }
            @if contract.ends_before_it_starts() {
                small { "La fecha de fin que publica la fuente es anterior a la firma." }
            }
        }),
        cell(html! {
            @if let Some(day) = contract.signed { (time::date(day)) }
            @if let Some(status) = &contract.status { small { (capital(status)) } }
        }),
        cell(seller(&contract.supplier)),
        num(amount(contract.value)),
    ]
}

/// Who it buys from, largest value first.
pub fn suppliers(contracts: &Contracts) -> Html {
    let key = |party: &Party| party.key().unwrap_or_else(|| party.name.clone());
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
            let name = party.several().to_owned();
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

/// Contracts that the totals leave out, with the reason.
pub fn left_out(contracts: &Contracts) -> Html {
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
