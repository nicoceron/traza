//! Every public body by how long it takes to pay.

use std::sync::Arc;

use serde::Deserialize;
use traza_access::plan::{self, Product};
use traza_kit::{Error, Result, Str, fmt, text::fold, unchecked};
use traza_reports::tabular::Format;
use traza_web::{
    Caller, Html, Out, Page, Query, Response, html,
    ui::{self, Cell, Column, Section, Tone, cell, num},
};

use super::{
    href,
    road::{Scale, strip},
};
use crate::{
    payments::{self, Board, Entry, LEAST, Pace},
    places,
    ui::{
        files,
        parts::{notice, page_of, sorting, sourced, step, unread},
    },
};

traza_kit::choice! {
    pub enum Order {
        Sooner = "antes" => "Pagan antes",
        Later = "tarde" => "Tardan más",
        Most = "facturas" => "Más facturas",
    }
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(deny_unknown_fields, default)]
pub struct Address {
    q: Str<0, 120>,
    dep: Option<Str<1, 2>>,
    orden: Option<Order>,
    pagina: Option<usize>,
    formato: Option<Format>,
}
unchecked!(Address);

async fn read(caller: &Caller) -> Result<Option<Arc<Board>>> {
    let app = caller.app.clone();
    tokio::task::spawn_blocking(move || payments::board(&app)).await.map_err(Error::internal)?
}

pub async fn page(caller: Caller, Query(address): Query<Address>) -> Out<Page> {
    caller.require("entity:read")?;
    let page = Page::new("Cuánto tardan en pagar las entidades", Section::Buyers)
        .crumb("/customers", "Compradores");
    if !plan::opens(&caller, Product::Buyer) {
        return Ok(page.body(closed()));
    }
    let board = match read(&caller).await {
        Ok(Some(board)) => board,
        Ok(None) => return Ok(page.body(waiting(payments::possible(&caller.app)?))),
        Err(error) => return Ok(page.body(unread(&error, "los pagos de SECOP II"))),
    };
    let page = page.lead(summary(&board));
    let body =
        html! { (form(&address)) (list(&address, &board)) (ui::more("Cómo se cuenta", method())) };
    Ok(sourced(page, caller.get(), &board.evidence, body))
}

/// The comparison as a file, with the filters and the order of the page.
pub async fn file(caller: Caller, Query(address): Query<Address>) -> Out<Response> {
    caller.require("entity:read")?;
    caller.read(|tx| plan::product(tx, Product::Buyer))?;
    let board = read(&caller).await?.ok_or_else(|| {
        Error::unavailable(
            "PAYMENTS_NOT_READY",
            "Traza todavía no tiene lista la comparación. Vuelve a intentarlo en unos minutos.",
        )
    })?;
    let sheet = files::payers(asked(&address, &board));
    let name = "cuanto-tardan-en-pagar";
    Ok(files::send(&caller, address.formato, name, sheet, &board.evidence)?)
}

/// All of them together, which is what each one is compared with.
fn summary(board: &Board) -> String {
    let bodies = fmt::count(board.entries.len() as u64, "entidad pagó", "entidades pagaron");
    let start = format!("En los últimos 12 meses {bodies} {LEAST} facturas de empresas o más.");
    match (board.all.half(), board.all.most()) {
        (Some(half), Some(most)) => format!(
            "{start} Entre todas, la mitad de las facturas esperó {} o menos y tres de cada cuatro {} o menos.",
            fmt::count(half, "día", "días"),
            fmt::count(most, "día", "días")
        ),
        _ => start,
    }
}

fn form(address: &Address) -> Html {
    html! {
        form.filters method="get" action="/customers/pagos" role="search" aria-label="Entidades" {
            (ui::search("q", "Entidad").value(&address.q).max(120).placeholder("Alcaldía, hospital, gobernación"))
            (ui::select("dep", "Departamento", ui::choices(places::DEPARTMENTS))
                .optional().placeholder("Todo el país").maybe(address.dep.as_ref()))
            @if let Some(order) = address.orden { (ui::hidden("orden", order)) }
            div { button.btn type="submit" { "Buscar" } }
        }
    }
}

/// Those that the address asks for, in its order.
fn asked<'a>(address: &Address, board: &'a Board) -> Vec<&'a Entry> {
    let words: Vec<String> = fold(&address.q).split_whitespace().map(str::to_owned).collect();
    let place = address.dep.as_deref().and_then(places::department);
    let wanted = |entry: &&Entry| {
        let name = fold(&entry.name);
        words.iter().all(|word| name.contains(word.as_str()))
            && address.dep.as_ref().is_none_or(|_| entry.department.as_deref() == place)
    };
    let mut found: Vec<&Entry> = board.entries.iter().filter(wanted).collect();
    match address.orden.unwrap_or(Order::Sooner) {
        Order::Sooner => {}
        Order::Later => found.sort_by_key(|entry| {
            std::cmp::Reverse((entry.pace.half(), entry.pace.most(), entry.pace.paid()))
        }),
        Order::Most => found.sort_by_key(|entry| std::cmp::Reverse(entry.pace.paid())),
    }
    found
}

fn list(address: &Address, board: &Arc<Board>) -> Html {
    let found = asked(address, board);
    if found.is_empty() {
        return ui::empty(
            "Ninguna entidad con esas palabras pagó suficientes facturas",
            html! { "Aquí están las que pagaron " (LEAST) " o más en los últimos 12 meses. Búscala entre los compradores para ver las facturas que tiene." },
            ui::small_btn("/customers", "Buscar entre los compradores"),
        );
    }
    let (shown, page, pages) = page_of(&found, address.pagina);
    let scale = Scale::for_all(shown.iter().map(|entry| &entry.pace));
    let columns = [
        Column::new("Entidad"),
        Column::new("Días de espera"),
        Column::num("La mitad"),
        Column::num("Tres de cada cuatro"),
        Column::num("Facturas pagadas"),
    ];
    let days = |days: Option<u32>| num(days.map(|days| fmt::count(days, "día", "días")));
    let rows = shown.iter().map(|entry| {
        vec![
            cell(html! {
                a href=(href(&entry.key)) { (entry.name) }
                @if let Some(place) = &entry.place { small { (place) } }
            }),
            cell(strip(&entry.pace, scale)),
            days(entry.pace.half()),
            days(entry.pace.most()),
            num(Some(fmt::int(entry.pace.paid()))),
        ]
    });
    html! {
        div.row.between {
            p { (fmt::count(found.len() as u64, "entidad", "entidades")) ". Entre una raya y otra hay " (scale.step) " días." }
            (sorting(address.orden.unwrap_or(Order::Sooner), Order::ALL, Order::label))
        }
        (ui::table(columns).label("Entidades por lo que tardan en pagar").rows(rows))
        (files::under(found.len(), page, pages))
        @if board.few > 0 {
            p {
                "Otras " (fmt::int(board.few as u64)) " no están porque pagaron menos de " (LEAST)
                " facturas. " a href="/customers" { "Búscalas por lo que compran" } "."
            }
        }
    }
}

/// The body beside the others, for its own pages.
pub fn beside(board: &Board, key: &str) -> Option<String> {
    let sooner = board.sooner(key)?;
    let others = board.entries.len().checked_sub(1).filter(|others| *others >= 2)?;
    let (all, rest) = (fmt::int(others as u64 + 1), fmt::int(others as u64));
    Some(match (sooner, others - sooner) {
        (0, _) => format!("Es la que paga antes entre {all} entidades."),
        (_, 0) => format!("Es la que más tarda entre {all} entidades."),
        (1, _) => format!("1 de las otras {rest} entidades paga antes."),
        _ => format!("{} de las otras {rest} entidades pagan antes.", fmt::int(sooner as u64)),
    })
}

/// How long a body takes, for a list of buyers.
pub fn cell_of(key: &str, pace: Option<&Pace>) -> Cell {
    let days = |days: u32| fmt::count(days, "día", "días");
    cell(html! {
        @match pace.and_then(|pace| pace.half().zip(pace.most())) {
            Some((half, most)) => {
                a href={ "/customers/" (step(key)) "#pagos" } { (days(half)) }
                small { "Tres de cada cuatro, en " (days(most)) }
            }
            None => span.muted { "Pocas facturas" },
        }
    })
}

fn waiting(possible: bool) -> Html {
    html! {
        @if possible {
            div id="preparando" data-poll="3000" {
                (notice(Tone::Info, "Traza está preparando la comparación", html! {
                    "Lee todas las facturas de los últimos 12 meses y tarda unos minutos la primera vez."
                }))
            }
        } @else {
            (notice(Tone::Info, "Para compararlas hace falta la copia de los pagos", html! {
                p { "Son millones de facturas y no se pueden preguntar una por una. Con la copia guardada Traza las compara todas. Mientras tanto puedes ver cuánto tarda cada entidad en su página." }
                div.row { (ui::small_btn("/datos", "Ver las copias")) (ui::small_btn("/customers", "Buscar una entidad")) }
            }))
        }
    }
}

fn closed() -> Html {
    notice(
        Tone::Info,
        "La comparación viene con un plan",
        html! {
            p { "Sin plan puedes ver cuánto tardó cada entidad en los últimos 12 meses, en su propia página." }
            div.row { (ui::small_btn("/planes", "Ver los planes")) (ui::small_btn("/customers", "Buscar una entidad")) }
        },
    )
}

fn method() -> Html {
    html! {
        ul {
            li { "Los días van desde que la entidad recibió la factura hasta que la pagó, según las fechas que ella misma registró en SECOP II." }
            li { "Cuentan las facturas de empresas que se pagaron en los últimos 12 meses. Las que siguen sin fecha de pago no están en estas cuentas. La página de cada entidad dice cuántas son." }
            li { "Cada cuenta de SECOP II aparece aparte. Una institución puede tener varias." }
        }
    }
}
