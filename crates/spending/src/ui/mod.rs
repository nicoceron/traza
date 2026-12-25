//! Pages about the money of public bodies.

mod body;
mod files;
mod nation;
mod parts;
mod project;
mod save;

pub(crate) use body::lead;
use rust_decimal::{Decimal, prelude::ToPrimitive};
use serde::Deserialize;
use traza_kit::{Str, fmt, unchecked};
use traza_market::parts::notice;
use traza_reports::tabular::Format;
use traza_web::{
    Html, Page, Req, Routes, html,
    ui::{self, Cell, Column, Section, Tone, cell, num},
};

use crate::{detail::Share, money::Amounts, period::Cut};

pub fn routes() -> Routes {
    Routes::new().merge(nation::routes()).merge(body::routes()).merge(project::routes())
}

/// The moment and the part of a report that an address asks for.
#[derive(Debug, Clone, Default, Deserialize)]
#[serde(deny_unknown_fields, default)]
struct Address {
    anio: Option<i32>,
    /// Month in which the report ends.
    corte: Option<u32>,
    sector: Option<Str<2, 2>>,
    pagina: Option<usize>,
    formato: Option<Format>,
}
unchecked!(Address);

fn page(title: impl Into<String>) -> Page {
    Page::new(title, Section::Territory).crumb("/markets", "Territorio")
}

/// What a plan adds.
fn closed(what: &str) -> Html {
    notice(
        Tone::Info,
        what,
        html! {
            p { "Vas a ver los sectores, de dónde sale cada peso, los proyectos y las empresas contratadas, año por año." }
            div.row { (ui::small_btn("/planes", "Ver los planes")) }
        },
    )
}

/// The years with reports and, of the one in view, how far into it they go.
fn moments(current: Cut, all: impl DoubleEndedIterator<Item = Cut> + Clone) -> Html {
    let Some(req) = Req::current() else { return html! {} };
    let mut years: Vec<i32> = all.clone().rev().map(|cut| cut.year).collect();
    years.dedup();
    let years = years.iter().map(ToString::to_string);
    let beside: Vec<Cut> = all.filter(|cut| cut.year == current.year).collect();
    let year = current.year.to_string();
    let link = |cut: &Cut| {
        req.with_params(&[("anio", Some(&year)), ("corte", Some(&cut.month.to_string()))])
    };
    html! {
        div.stack.tight {
            nav aria-label="Año" {
                ul.chips {
                    @for one in years {
                        li { a.chip href=(req.with_param("anio", Some(&one)))
                            aria-current=[(one == year).then_some("true")] { (one) } }
                    }
                }
            }
            @if beside.len() > 1 {
                nav aria-label="Hasta qué mes" {
                    ul.chips {
                        @for cut in &beside {
                            li { a.chip href=(link(cut))
                                aria-current=[(*cut == current).then_some("true")] { (cut.label()) } }
                        }
                    }
                }
            }
        }
    }
}

/// One line of a table of money.
struct Row {
    name: String,
    href: Option<String>,
    /// What the name means, where it needs it.
    note: Option<String>,
    amounts: Amounts,
}

impl Row {
    fn new(name: impl Into<String>, amounts: Amounts) -> Self {
        Self { name: name.into(), href: None, note: None, amounts }
    }

    fn href(mut self, href: impl Into<String>) -> Self {
        self.href = Some(href.into());
        self
    }

    fn note(mut self, note: Option<impl Into<String>>) -> Self {
        self.note = note.map(Into::into);
        self
    }
}

impl From<&Share> for Row {
    fn from(share: &Share) -> Self {
        Self::new(share.name.clone(), share.amounts)
    }
}

/// How to read the bars. It goes once, before the first table that has them.
fn legend() -> Html {
    html! {
        p.muted { "Cada barra es lo que comprometió, y la parte oscura es lo que ya pagó." }
    }
}

/// What was committed and paid for several things, each with its bar.
fn money(what: &str, label: &str, rows: &[Row]) -> Html {
    let most = rows.iter().map(|row| row.amounts.committed).max().unwrap_or_default();
    let columns = [
        Column::new(what),
        Column::new("Avance"),
        Column::num("Comprometió"),
        Column::num("Pagó"),
        Column::num("Parte pagada"),
    ];
    let rows = rows.iter().map(|row| {
        vec![
            cell(html! {
                @if let Some(href) = &row.href { a href=(href) { (row.name) } } @else { (row.name) }
                @if let Some(note) = &row.note { small { (note) } }
            }),
            cell(bar(&row.amounts, most)),
            num(Some(fmt::cop_short(row.amounts.committed))),
            num(Some(fmt::cop_short(row.amounts.paid))),
            part(&row.amounts),
        ]
    });
    html! { (ui::table(columns).label(label).rows(rows)) }
}

/// The part that is paid, as a number.
fn part(amounts: &Amounts) -> Cell {
    num(amounts.done().map(percent))
}

fn percent(share: Decimal) -> String {
    // Something that is almost done is not done.
    let whole = share.round();
    let share = if whole == Decimal::ONE_HUNDRED && share < Decimal::ONE_HUNDRED {
        share.trunc_with_scale(1)
    } else {
        whole
    };
    format!("{} %", fmt::dec(share, 1))
}

/// What was committed, and inside it what was paid, against the largest of the table.
fn bar(amounts: &Amounts, most: Decimal) -> Html {
    let share = |value: Decimal| {
        let of = value.checked_mul(Decimal::ONE_HUNDRED).and_then(|value| value.checked_div(most));
        of.and_then(|share| share.to_f64()).unwrap_or_default().clamp(0.0, 100.0)
    };
    html! {
        div.spent aria-hidden="true" {
            i style=(format!("--v:{:.2}", share(amounts.committed))) {}
            b style=(format!("--v:{:.2}", share(amounts.paid))) {}
        }
    }
}

/// How the amounts are made, for who wants to check them.
fn method() -> Html {
    html! {
        ul {
            li { "Las cifras son las que cada entidad reporta a la Contraloría en el formato CUIPO, cuatro veces al año. Van en pesos y suman desde enero." }
            li { "Comprometer es firmar un contrato o un acto que aparta el dinero. Obligar es recibir el bien o el servicio y quedar debiéndolo. Pagar es girar el dinero." }
            li { "Traza cuenta el presupuesto del año, con lo que años anteriores dejaron comprometido para él. Las reservas y las cuentas por pagar van aparte." }
            li { "La fuente publica cada total junto a sus partes. Traza suma solo el último nivel de cada cuenta y lo compara con el total que reportó la entidad." }
            li { "El sector sale de los dos primeros números del código de producto, según la clasificación del Departamento Nacional de Planeación." }
        }
    }
}
