//! The invoices behind the numbers: how long each one waited, one by one and as a file.

use traza_access::plan::{self, Product};
use traza_kit::{fmt, text::slug, time};
use traza_reports::tabular::{Cell as Written, Sheet};
use traza_web::{
    Caller, Html, Out, Path, Query, Req, Response, html,
    ui::{self, Cell, Column, cell, num},
};

use super::{Address, words::left_out};
use crate::{
    buyers::unit::unit,
    payments::{Invoice, Invoices, Pace, Wait, of_buyer, wait_of},
    ui::{
        contract, files,
        parts::{EXTRA, MAIN, amount, inside, page_of, within},
    },
};

/// Those of the period that waited as long as the address says.
fn asked<'a>(address: &Address, found: &'a Invoices) -> Vec<&'a Invoice> {
    let today = time::today();
    let mut items = found.of(address.span());
    items.retain(|invoice| address.espera.is_none_or(|wait| wait_of(invoice, today) == wait));
    items
}

pub fn section(address: &Address, found: &Invoices, pace: &Pace) -> Html {
    if pace.is_empty() {
        return html! {};
    }
    let items = asked(address, found);
    let (shown, page, pages) = page_of(&items, address.pagina);
    let columns = [
        Column::new("Contrato"),
        Column::fit("Recibida"),
        Column::fit("Pagada"),
        Column::num("Espera"),
        Column::num("Valor"),
    ];
    let link = |wait: Option<Wait>| {
        let here = Req::current().map(|req| req.with_param("espera", wait.map(Wait::as_str)));
        format!("{}#facturas", here.unwrap_or_default())
    };
    html! {
        section {
            h2 { "Cuánto esperó cada factura" }
            (ui::figure_list(&waits(pace, |wait| link(Some(wait)))))
        }
        section id="facturas" {
            h2 { (heading(address)) }
            @if address.espera.is_some() { p { a href=(link(None)) { "Volver a ver todas las del periodo" } } }
            @if items.is_empty() { p { "No hay ninguna en este periodo." } }
            @else {
                (ui::table(columns).label("Facturas").rows(shown.iter().map(|invoice| row(invoice))))
                (files::under(items.len(), page, pages))
            }
        }
    }
}

fn heading(address: &Address) -> String {
    match address.espera {
        None => "Todas las facturas".into(),
        Some(Wait::Unpaid) => "Facturas sin fecha de pago".into(),
        Some(Wait::Apart) => "Facturas que no cuentan".into(),
        Some(wait) => format!("Facturas que esperaron {}", inside(wait.label())),
    }
}

/// How many waited so long, with the way to see them.
fn waits(pace: &Pace, link: impl Fn(Wait) -> String) -> Vec<(String, Option<String>, f64, String)> {
    let mut rows = pace.waits().to_vec();
    let others = [(Wait::Unpaid, pace.unpaid), (Wait::Apart, pace.apart())];
    rows.extend(others.into_iter().filter(|(_, count)| *count > 0));
    let most = rows.iter().map(|(_, count)| *count).max().unwrap_or(1).max(1);
    let row = |(wait, count): (Wait, u32)| {
        let share = f64::from(count) / f64::from(most) * 100.0;
        let href = (count > 0).then(|| link(wait));
        (wait.label().to_owned(), href, share, fmt::count(count, "factura", "facturas"))
    };
    rows.into_iter().map(row).collect()
}

fn row(invoice: &Invoice) -> Vec<Cell> {
    let day = |day: Option<chrono::NaiveDate>| day.map(time::date);
    let waiting = invoice.received.filter(|_| invoice.paid.is_none() && !invoice.void());
    let waiting = waiting.map(|from| (time::today() - from).num_days());
    let days = invoice.days().map(|days| fmt::count(days, "día", "días"));
    let sound = left_out(invoice).is_none();
    vec![
        cell(html! {
            (contract::named(invoice.contract.as_deref(), invoice.reference.as_deref()))
            small { a href={ "/suppliers/" (invoice.nit) } { (invoice.supplier) } }
            @if let Some(number) = &invoice.number { small { "Factura " (number) } }
        }),
        cell(html! {
            @match day(invoice.received) { Some(day) => (day), None => span.muted { "Sin fecha" } }
        }),
        cell(html! {
            @match day(invoice.paid) { Some(day) => (day), None => span.muted { "Sin fecha" } }
            @if let Some(why) = left_out(invoice) { small { (why) } }
        }),
        num(days.filter(|_| sound).or_else(|| {
            waiting.map(|days| format!("Llegó hace {}", fmt::count(days, "día", "días")))
        })),
        num(amount(invoice.value)),
    ]
}

pub async fn file(
    caller: Caller,
    Path(key): Path<String>,
    Query(address): Query<Address>,
) -> Out<Response> {
    caller.require("entity:read")?;
    caller.read(|tx| plan::product(tx, Product::Buyer))?;
    let own = || (caller.app.clone(), key.clone());
    let ((a, k), (b, l)) = (own(), own());
    let (found, unit) = tokio::join!(
        within(MAIN, async move { of_buyer(&a, &k, None).await }),
        within(EXTRA, async move { unit(&b, &l).await }),
    );
    let found = found?;
    let names = [
        "Contrato",
        "Referencia",
        "Proveedor",
        "NIT",
        "Factura",
        "Estado",
        "Recibida",
        "Pagada",
        "Días de espera",
        "Valor en pesos",
        "Por qué no cuenta",
    ];
    let mut sheet = Sheet::new("Facturas", names);
    sheet.rows.extend(asked(&address, &found).into_iter().map(line));
    let name = unit.ok().flatten().map(|unit| slug(&unit.names[0]));
    let name = format!("pagos-{}", name.unwrap_or_else(|| slug(&key)));
    Ok(files::send(&caller, address.formato, &name, sheet, [&found.evidence])?)
}

fn line(invoice: &Invoice) -> Vec<Written> {
    let why = left_out(invoice);
    let days = invoice.days().filter(|_| why.is_none());
    vec![
        Written::text(invoice.contract.as_ref()),
        Written::text(invoice.reference.as_ref()),
        Written::text(Some(&invoice.supplier)),
        Written::text(Some(&invoice.nit)),
        Written::text(invoice.number.as_ref()),
        Written::text(invoice.state.as_ref()),
        Written::day(invoice.received),
        Written::day(invoice.paid),
        Written::number(days),
        Written::number(invoice.value),
        Written::text(why),
    ]
}
