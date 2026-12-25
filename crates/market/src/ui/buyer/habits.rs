//! How a buying unit behaves with whoever sells to it: how long it takes to pay, how many
//! companies offer and what happens to its contracts after they are signed.

use traza_kit::{Result, fmt, text::together};
use traza_web::{
    App, Html, Req, html,
    ui::{self, Column, cell, num},
};

use crate::{
    buyers::{
        offers::{LEAST, Offers, Tally},
        search::{Contracts, Search},
    },
    life::{After, Shift},
    payments::{Invoices, Span},
    ui::{address::since, parts::unread_part, payments},
};

pub fn payments(app: &App, key: &str, nit: Option<&str>, found: &Result<Invoices>) -> Html {
    let found = match found {
        Ok(found) => found,
        Err(error) => {
            return html! {
                section id="pagos" {
                    h2 { "Cuánto tarda en pagar" }
                    (unread_part(error, "los pagos de SECOP II"))
                }
            };
        }
    };
    let pace = found.pace(Span::Last);
    html! {
        section id="pagos" {
            h2 { "Cuánto tarda en pagar" }
            p { (payments::speed(&pace, Span::Last)) }
            (payments::road(&pace))
            @if let Some(unpaid) = payments::unpaid(&pace) { p { (unpaid) } }
            @if let Some(standing) = payments::standing(app, key) {
                p { (standing) " " a href="/customers/pagos" { "Compararla con las demás" } }
            }
            div.row {
                @if !found.items.is_empty() {
                    (ui::small_btn(&payments::href(key), "Ver sus pagos uno por uno"))
                }
                @if let Some(nit) = nit {
                    (ui::small_btn(&format!("/markets/dinero/entidades?nit={nit}"), "En qué gasta su dinero"))
                }
            }
        }
    }
}

pub fn offers(found: &Result<Offers>) -> Html {
    html! {
        section id="ofertas" {
            h2 { "Cuántas ofertas recibe" }
            @match found {
                Err(error) => (unread_part(error, "los procesos de SECOP II")),
                Ok(found) if found.all.processes() == 0 => p {
                    "No tiene procesos que recibieran ofertas en los últimos 12 meses en SECOP II."
                },
                Ok(found) => {
                    p { (rivals(&found.all)) }
                    (ui::figure_list(&bars(&found.all)))
                    @if found.ways.len() > 1 { (ui::more("Por modalidad", ways(&found.ways))) }
                }
            }
        }
    }
}

/// How often a company was alone, which is what whoever sells wants to know.
fn rivals(tally: &Tally) -> String {
    let (total, alone, nobody) = (tally.processes(), tally.with(1), tally.with(0));
    let mut text = match (total, alone) {
        (1, 1) => {
            "En su único proceso con cierre en los últimos 12 meses se presentó una sola empresa."
                .to_owned()
        }
        (1, _) => "Tuvo un solo proceso con cierre en los últimos 12 meses.".to_owned(),
        (_, 0) => format!(
            "Cerró {} procesos en los últimos 12 meses y en ninguno se presentó una sola empresa.",
            fmt::int(total)
        ),
        _ if alone == total => format!(
            "En sus {} procesos con cierre en los últimos 12 meses se presentó una sola empresa.",
            fmt::int(total)
        ),
        _ => format!(
            "En {} de sus {} procesos con cierre en los últimos 12 meses se presentó una sola empresa.",
            fmt::int(alone),
            fmt::int(total)
        ),
    };
    if nobody > 0 && total > 1 {
        text += &format!(" {} sin ofertas.", fmt::count(nobody, "cerró", "cerraron"));
    }
    if let Some(half) = tally.half().filter(|half| total >= LEAST && *half > 1) {
        text += &format!(" En la mitad hubo {half} empresas o menos.");
    }
    text
}

fn bars(tally: &Tally) -> Vec<(String, Option<String>, f64, String)> {
    let four = tally.processes() - (0..4).map(|companies| tally.with(companies)).sum::<u64>();
    let rows = [
        ("Ninguna empresa", tally.with(0)),
        ("Una empresa", tally.with(1)),
        ("Dos empresas", tally.with(2)),
        ("Tres empresas", tally.with(3)),
        ("Cuatro o más", four),
    ];
    let most = rows.iter().map(|(_, processes)| *processes).max().unwrap_or(1).max(1) as f64;
    let row = |(name, processes): (&str, u64)| {
        let share = processes as f64 / most * 100.0;
        (name.to_owned(), None, share, fmt::count(processes, "proceso", "procesos"))
    };
    rows.into_iter().map(row).collect()
}

fn ways(ways: &[(String, Tally)]) -> Html {
    let columns =
        [Column::new("Modalidad"), Column::num("Procesos"), Column::num("Con una sola empresa")];
    let rows = ways.iter().map(|(way, tally)| {
        vec![cell(way), num(Some(fmt::int(tally.processes()))), num(Some(fmt::int(tally.with(1))))]
    });
    html! { (ui::table(columns).label("Ofertas por modalidad").rows(rows)) }
}

pub fn after(found: &Result<After>, contracts: &Contracts, search: &Search) -> Html {
    if contracts.contracts.is_empty() {
        return html! {};
    }
    html! {
        section id="despues" {
            h2 { "Qué pasa después de la firma" }
            @match found {
                Err(error) => (unread_part(error, "los cambios de los contratos")),
                Ok(found) => {
                    p { (changes(found, contracts, search)) }
                    (ui::figure_list(&shifts(found, contracts)))
                }
            }
        }
    }
}

/// `De sus 46 contratos desde enero de 2024, 5 tuvieron más plazo y 2 se suspendieron.`
fn changes(found: &After, contracts: &Contracts, search: &Search) -> String {
    let whole = found.seen() >= contracts.contracts.len();
    let start = match (whole, found.seen()) {
        (true, 1) => format!("Su único contrato {}", since(search)),
        (true, seen) => format!("De sus {} contratos {}", fmt::int(seen as u64), since(search)),
        (false, seen) => format!("De sus {} contratos más recientes", fmt::int(seen as u64)),
    };
    let told: Vec<String> = Shift::ALL
        .iter()
        .filter_map(|shift| {
            let count = found.with(&contracts.contracts, *shift).len() as u64;
            let (one, many) = match shift {
                Shift::Longer => ("tuvo más plazo", "tuvieron más plazo"),
                Shift::Dearer => ("recibió más dinero", "recibieron más dinero"),
                Shift::Stopped => ("se suspendió", "se suspendieron"),
            };
            (count > 0).then(|| fmt::count(count, one, many))
        })
        .collect();
    match (told.is_empty(), whole && found.seen() == 1) {
        (true, true) => format!("{start} no cambió."),
        (true, false) => format!("{start}, ninguno tuvo más plazo ni más dinero ni se suspendió."),
        (false, true) => format!("{start} cambió: {}.", together(&told, "y")),
        (false, false) => format!("{start}, {}.", together(&told, "y")),
    }
}

fn shifts(found: &After, contracts: &Contracts) -> Vec<(String, Option<String>, f64, String)> {
    let row = |shift: &Shift| {
        let count = found.with(&contracts.contracts, *shift).len();
        let share = count as f64 / found.seen().max(1) as f64 * 100.0;
        let here = Req::current().map(|req| req.with_param("cambio", Some(shift.as_str())));
        let href = here.filter(|_| count > 0).map(|here| format!("{here}#contratos"));
        let value = fmt::count(count as u64, "contrato", "contratos");
        (shift.label().to_owned(), href, share, value)
    };
    Shift::ALL.iter().map(row).collect()
}
