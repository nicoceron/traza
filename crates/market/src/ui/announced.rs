//! What public entities have announced: processes that are open and plans for the coming
//! months. The ones a person picks become an opportunity.

use chrono::NaiveDate;
use traza_kit::{
    fmt,
    text::{capital, excerpt},
    time,
};
use traza_web::{
    Html, html,
    ui::{self, Cell, Column, Mark, Tone, cell, num},
};

use super::{
    address::{Address, Stage, topic},
    buyers::Board,
    files,
    parts::{amount, notice, outside, page_of, step, unread},
    save,
};
use crate::buyers::{
    announced::{Announced, Announcement},
    search::Search,
};

pub fn processes(address: &Address, search: &Search, board: &Board) -> Html {
    let found = match &board.processes {
        Ok(found) => found,
        Err(error) => return unread(error, "los procesos de SECOP II"),
    };
    if found.items.is_empty() {
        return ui::empty(
            "No hay procesos abiertos con esas palabras",
            html! { "Así estaba SECOP II el " (time::moment(found.evidence.fetched_at)) ". Mira quién lo ha comprado antes para saber cuándo puede abrir otro." },
            ui::small_btn(&address.link("/customers", &[]), "Ver quién lo compra"),
        );
    }
    let columns = [
        Column::new("Qué piden"),
        Column::new("Entidad"),
        Column::fit("Cierra"),
        Column::num("Precio base"),
    ];
    let rows = |shown: &[Announcement]| -> Vec<Vec<Cell>> {
        shown.iter().map(|item| process(address, item, board)).collect()
    };
    page(address, search, found, Stage::Processes, columns, rows)
}

pub fn plans(address: &Address, search: &Search, board: &Board) -> Html {
    let found = match &board.plans {
        Ok(found) => found,
        Err(error) => return unread(error, "los planes de compra de SECOP II"),
    };
    if found.items.is_empty() {
        return ui::empty(
            "Ningún plan de compra futuro tiene esas palabras",
            html! { "Así estaba SECOP II el " (time::moment(found.evidence.fetched_at)) ". Las entidades publican sus planes en enero y los cambian durante el año." },
            ui::small_btn(&address.link("/customers", &[]), "Ver quién lo compra"),
        );
    }
    let columns = [
        Column::new("Qué planean comprar"),
        Column::new("Entidad"),
        Column::fit("Empieza"),
        Column::num("Valor previsto"),
    ];
    let rows = |shown: &[Announcement]| -> Vec<Vec<Cell>> {
        shown.iter().map(|item| plan(address, item, board)).collect()
    };
    html! {
        @if search.department.is_some() {
            (notice(Tone::Info, "Estos planes son de todo el país", "La fuente no dice en qué departamento está la entidad que planea la compra."))
        }
        (page(address, search, found, Stage::Plans, columns, rows))
    }
}

fn page(
    address: &Address,
    search: &Search,
    found: &Announced,
    stage: Stage,
    columns: [Column; 4],
    rows: impl Fn(&[Announcement]) -> Vec<Vec<Cell>>,
) -> Html {
    let (shown, page, pages) = page_of(&found.items, address.pagina);
    let caption = if stage == Stage::Plans {
        "Primero los que empiezan antes"
    } else {
        "Primero los que cierran antes"
    };
    html! {
        @if !found.evidence.complete {
            (notice(Tone::Warn, "Hay más de los que caben aquí", html! {
                "Se muestran " (fmt::int(found.evidence.rows as u64)) ". Agrega una palabra o una categoría para ver los que faltan."
            }))
        }
        (ui::table(columns).caption(caption).rows(rows(shown)))
        (files::under(found.items.len(), page, pages))
        (save::form(address, stage, None, &capital(&topic(search))))
    }
}

/// The checkbox of a record, with its text and its page at the source.
fn record(item: &Announcement) -> Cell {
    let record = &item.record;
    cell(html! {
        (save::pick(&record.observation_id, excerpt(&record.description, 220), false))
        small { (source_link(record.source_url.as_deref())) }
    })
}

/// The record in the official site, or why there is no link to it.
pub fn source_link(url: Option<&str>) -> Html {
    match url {
        Some(url) => outside(url, "Ver en SECOP II"),
        None => html! { "La fuente no trae un enlace oficial" },
    }
}

pub fn closing(item: &Announcement) -> Html {
    let today = time::today();
    html! {
        @match item.closes {
            Some(day) => {
                (ui::mark(if (day - today).num_days() <= 15 { Mark::Due } else { Mark::Open }, &time::date(day)))
                small { (remaining(day, today)) }
            }
            None => span.muted { "Sin fecha" },
        }
    }
}

/// `2 procesos abiertos, el primero cierra el 22 ene 2027`
pub fn open_now<'a>(items: impl Iterator<Item = &'a Announcement>) -> Option<String> {
    let items: Vec<_> = items.collect();
    let first = items.first()?;
    let count = fmt::count(items.len() as u64, "proceso abierto", "procesos abiertos");
    Some(match (first.closes, items.len()) {
        (Some(day), 1) => format!("{count}, cierra el {}", time::date(day)),
        (Some(day), _) => format!("{count}, el primero cierra el {}", time::date(day)),
        (None, _) => count,
    })
}

fn remaining(day: NaiveDate, today: NaiveDate) -> String {
    match (day - today).num_days() {
        ..=0 => "Cierra hoy".into(),
        1 => "Cierra mañana".into(),
        days => format!("Cierra en {days} días"),
    }
}

pub fn starting(item: &Announcement) -> Html {
    html! {
        @match item.month {
            Some(month) => (capital(&month.long())),
            None => span.muted { "Sin fecha" },
        }
    }
}

fn process(address: &Address, item: &Announcement, board: &Board) -> Vec<Cell> {
    vec![record(item), entity(address, item, board), cell(closing(item)), num(amount(item.price))]
}

fn plan(address: &Address, item: &Announcement, board: &Board) -> Vec<Cell> {
    vec![record(item), entity(address, item, board), cell(starting(item)), num(amount(item.price))]
}

/// Who announces it and what they bought before.
fn entity(address: &Address, item: &Announcement, board: &Board) -> Cell {
    let href = address.link(&format!("/customers/{}", step(&item.buyer)), &[]);
    let before = board.buyer(&item.buyer).map(|buyer| buyer.total.contracts);
    cell(html! {
        a href=(href) { (item.record.buyer_name) }
        @match before {
            Some(before) => small { "Ya firmó " (fmt::count(before, "contrato", "contratos")) " de esto" },
            None if board.buyers.is_ok() => small { "Sin contratos anteriores de esto" },
            None => {},
        }
    })
}
