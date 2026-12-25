//! The parts of the page of a contract, each one with what a source says about it.

use chrono::NaiveDate;
use traza_kit::{fmt, nit, text::capital, time};
use traza_web::{
    Html, html,
    ui::{self, Cell, Column, Mark, cell, num},
};

use super::day;
use crate::{
    life::{Delivery, Event, Guarantee, One},
    names::sentence,
    payments::{Invoice, Invoices, Wait, wait_of},
    ui::{
        announced::source_link,
        parts::{amount, seller},
        payments::left_out,
    },
};

/// Invoices, guarantees and deliveries that show before the rest is folded.
const SHOWN: usize = 12;

/// Everything with a day, the oldest first, and where today falls.
pub fn story(events: &[Event]) -> Html {
    if events.is_empty() {
        return html! {};
    }
    let today = time::today();
    html! {
        section id="historia" {
            h2 { "Qué ha pasado" }
            ol.history.days {
                @for event in events {
                    li.next[event.on > today] {
                        (day(event.on))
                        div {
                            (event.title)
                            @if let Some(detail) = &event.detail { small { (detail) } }
                        }
                    }
                }
            }
        }
    }
}

pub fn payments(found: &Invoices) -> Html {
    let today = time::today();
    let mut items: Vec<&Invoice> = found.items.iter().collect();
    items.sort_by_key(|invoice| (invoice.received.or(invoice.paid), invoice.number.clone()));
    let columns = [
        Column::new("Factura"),
        Column::fit("Recibida"),
        Column::fit("Pagada"),
        Column::num("Espera"),
        Column::num("Valor"),
    ];
    let when = |on: Option<NaiveDate>| html! { @match on { Some(on) => (time::date(on)), None => span.muted { "Sin fecha" } } };
    let row = |invoice: &&Invoice| -> Vec<Cell> {
        let why = left_out(invoice);
        let days = match (wait_of(invoice, today), invoice.received) {
            (Wait::Apart, _) => None,
            (Wait::Unpaid, Some(from)) => {
                let days = fmt::count((today - from).num_days(), "día", "días");
                Some(format!("Llegó hace {days}"))
            }
            _ => invoice.days().map(|days| fmt::count(days, "día", "días")),
        };
        vec![
            cell(html! {
                (invoice.number.as_deref().unwrap_or("Sin número"))
                @if let Some(state) = &invoice.state { small { (capital(state)) } }
            }),
            cell(when(invoice.received)),
            cell(html! { (when(invoice.paid)) @if let Some(why) = why { small { (why) } } }),
            num(days),
            num(amount(invoice.value)),
        ]
    };
    let rows: Vec<_> = items.iter().map(row).collect();
    html! {
        section id="pagos" {
            h2 { "Pagos" }
            @if rows.is_empty() { p { "SECOP II no tiene facturas de este contrato." } }
            @else { (folded("Pagos", columns, rows, "pagos")) }
        }
    }
}

/// A table that shows its first rows and folds the others.
fn folded<const N: usize>(
    label: &str,
    columns: [Column; N],
    mut rows: Vec<Vec<Cell>>,
    many: &str,
) -> Html
where
    Column: Clone,
{
    let rest = if rows.len() > SHOWN + 3 { rows.split_off(SHOWN) } else { Vec::new() };
    let more = format!("Ver {} {many} más", fmt::int(rest.len() as u64));
    let again = columns.clone();
    html! {
        (ui::table(columns).label(label).rows(rows))
        @if !rest.is_empty() {
            (ui::more(&more, ui::table(again).label(format!("Más {many}")).rows(rest)))
        }
    }
}

/// Until when each risk is covered, and whether that day is close.
pub fn guarantees(items: &[Guarantee]) -> Html {
    if items.is_empty() {
        return html! {};
    }
    let today = time::today();
    let columns = [
        Column::new("Qué cubre"),
        Column::new("Aseguradora"),
        Column::fit("Vigente hasta"),
        Column::num("Valor"),
    ];
    let until = |item: &Guarantee| match item.until {
        None => html! { span.muted { "Sin fecha" } },
        Some(on) if on < today => ui::mark(Mark::Stop, &format!("Venció el {}", time::date(on))),
        Some(on) if (on - today).num_days() <= 30 => ui::mark(Mark::Due, &time::date(on)),
        Some(on) => ui::mark(Mark::Full, &time::date(on)),
    };
    let row = |item: &Guarantee| {
        vec![
            cell(html! {
                (item.covers)
                @if let Some(number) = &item.number { small { "Póliza " (number) } }
            }),
            cell(html! {
                (item.insurer.as_deref().map_or_else(|| "Sin dato".into(), sentence))
                @if let Some(state) = &item.state { small { (state) } }
            }),
            cell(until(item)),
            num(amount(item.value)),
        ]
    };
    html! {
        section id="garantias" {
            h2 { "Garantías" }
            (folded("Garantías", columns, items.iter().map(row).collect(), "garantías"))
        }
    }
}

pub fn deliveries(items: &[Delivery]) -> Html {
    if items.is_empty() {
        return html! {};
    }
    let today = time::today();
    let columns = [
        Column::new("Entrega"),
        Column::fit("Esperada"),
        Column::fit("Recibida"),
        Column::num("Avance"),
    ];
    let share = |value: rust_decimal::Decimal| format!("{} %", fmt::dec(value.normalize(), 0));
    let row = |item: &Delivery| {
        let late = item.came.is_none() && item.due.is_some_and(|due| due < today);
        vec![
            cell(&item.name),
            cell(html! { @if let Some(due) = item.due { (time::date(due)) } }),
            cell(html! {
                @match item.came {
                    Some(came) => (time::date(came)),
                    None if late => (ui::mark(Mark::Due, "Atrasada")),
                    None => span.muted { "Pendiente" },
                }
            }),
            cell(html! {
                @if let Some(real) = item.real { (share(real)) }
                @if let Some(planned) = item.planned.filter(|planned| Some(*planned) != item.real) {
                    small { "Esperado " (share(planned)) }
                }
            }),
        ]
    };
    html! {
        section id="entregas" {
            h2 { "Entregas" }
            (folded("Entregas", columns, items.iter().map(row).collect(), "entregas"))
        }
    }
}

/// The number of a contract, which only breaks before its digits.
fn whole(id: &str) -> Html {
    html! {
        @match id.rsplit_once('.') {
            Some((start, digits)) => { (start) "." wbr; (digits) }
            None => (id),
        }
    }
}

/// What the row of the contract says about it.
pub fn facts(one: &One) -> Html {
    let (contract, facts) = (&one.contract, &one.facts);
    let supplier = &contract.supplier;
    let said = |value: bool| if value { "Sí" } else { "No" };
    let text = |value: Option<String>| value.map(|value| html! { (value) });
    let rows = [
        ("Proveedor", Some(seller(supplier))),
        ("NIT del proveedor", text(supplier.nit.as_deref().map(nit::display))),
        ("Estado", text(contract.status.as_deref().map(capital))),
        ("Tipo", text(contract.kind.as_deref().map(sentence))),
        ("Cómo se contrató", text(contract.way.as_deref().map(sentence))),
        ("Justificación", text(facts.why.clone())),
        ("Empezó", text(facts.starts.map(time::date))),
        ("Duración", text(facts.duration.clone())),
        ("De dónde sale el dinero", text(facts.funds.clone())),
        ("Facturado", text(amount(facts.billed))),
        ("Por pagar", text(amount(facts.pending))),
        ("Se puede prorrogar", text(facts.extendable.map(|yes| said(yes).into()))),
        ("Liquidado", text(facts.liquidated.map(|yes| said(yes).into()))),
        ("Número", Some(whole(&contract.id))),
        ("Actualizado en SECOP II", text(facts.updated.map(time::date))),
    ];
    let rows = rows.into_iter().filter_map(|(name, value)| Some((name, value?)));
    html! {
        section {
            h2 { "Datos del contrato" }
            (ui::facts_lines(rows))
            p { (source_link(contract.url.as_deref())) }
        }
    }
}
