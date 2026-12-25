//! How long a public body takes to pay: one body, year by year and with every invoice behind the
//! numbers, and all of them side by side.

mod board;
mod invoices;
mod road;
mod roads;
mod words;

use serde::Deserialize;
use traza_access::{
    plan::{self, Product},
    ui::offer,
};
use traza_kit::{fmt, time, unchecked};
use traza_web::{
    App, Caller, Html, Out, Page, Path, Query, Routes, html,
    ui::{self, Column, Tone, cell, num},
};

use super::{
    front,
    parts::{EXTRA, MAIN, notice, sourced, step, unread, within},
};
use crate::{
    buyers::unit::unit,
    payments::{self, Invoices, LEAST, Pace, Span, Wait, of_buyer, years},
};

pub use board::{beside, cell_of, summary};
pub use road::road;
use road::{Scale, strip};
pub use roads::roads;
pub use words::{answer, left_out, speed, unpaid};

pub(super) fn routes() -> Routes {
    Routes::new()
        .open("/customers/pagos", board::page)
        .page("/customers/pagos/archivo", board::file)
        .open("/customers/{buyer}/pagos", page)
        .page("/customers/{buyer}/pagos/archivo", invoices::file)
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(deny_unknown_fields, default)]
pub struct Address {
    /// Payments of one year. Without it, the last twelve months.
    anio: Option<i32>,
    /// Invoices that waited so long.
    espera: Option<Wait>,
    pagina: Option<usize>,
    formato: Option<traza_reports::tabular::Format>,
}
unchecked!(Address);

impl Address {
    fn span(&self) -> Span {
        self.anio.map_or(Span::Last, Span::Year)
    }
}

/// Address of the payments of a body.
pub fn href(key: &str) -> String {
    format!("/customers/{}/pagos", step(key))
}

/// Where a body stands among all of them, when this installation can tell.
pub fn standing(app: &App, key: &str) -> Option<String> {
    payments::board(app).ok().flatten().and_then(|board| beside(&board, key))
}

async fn page(
    caller: Caller,
    Path(key): Path<String>,
    Query(address): Query<Address>,
) -> Out<Page> {
    caller.require("entity:read")?;
    let whole = plan::opens(&caller, Product::Buyer);
    let address = if whole { address } else { Address::default() };
    let reach = (!whole).then_some(Span::Last);
    let own = || (caller.app.clone(), key.clone());
    let ((a, k), (b, l)) = (own(), own());
    let (found, unit) = tokio::join!(
        within(MAIN, async move { of_buyer(&a, &k, reach).await }),
        within(EXTRA, async move { unit(&b, &l).await }),
    );
    let unit = unit.ok().flatten();
    let name = unit.as_ref().map(|unit| unit.names[0].as_str());
    let title = format!("Pagos de {}", name.unwrap_or("esta entidad"));
    let page = front::page(title)
        .crumb(front::href(&key, name.unwrap_or_default()), name.unwrap_or("La entidad"));
    let found = match found {
        Ok(found) => found,
        Err(error) => return Ok(page.body(unread(&error, "los pagos de SECOP II"))),
    };
    let span = address.span();
    let pace = found.pace(span);
    let evidence = std::iter::once(&found.evidence).chain(unit.iter().map(|unit| &unit.evidence));
    let page = page.lead(words::speed(&pace, span));
    let beside = whole.then(|| standing(&caller.app, &key)).flatten();
    let body = html! {
        @if whole { (periods(&found, span)) }
        @if !found.evidence.complete { (cut(&found)) }
        (road(&pace))
        (figures(&pace))
        @if let Some(unpaid) = words::unpaid(&pace) { p { (unpaid) } }
        @if whole {
            @if let Some(beside) = beside.filter(|_| span == Span::Last) {
                p { (beside) " " a href="/customers/pagos" { "Compararla con las demás" } }
            }
            (by_year(&found))
            (invoices::section(&address, &found, &pace))
        } @else { (closed()) }
        (ui::more("Cómo se cuenta", method()))
    };
    Ok(sourced(page, caller.get(), evidence, body))
}

/// What only a plan opens.
fn closed() -> Html {
    notice(
        Tone::Info,
        "Los otros años y cada factura vienen con un plan",
        html! {
            p { "Así puedes abrir los pagos que hay detrás de cada número y ver si la entidad mejora o empeora." }
            (offer())
        },
    )
}

fn cut(found: &Invoices) -> Html {
    notice(
        Tone::Warn,
        "Aquí no están todas sus facturas",
        html! {
            "Son las " (fmt::int(found.evidence.rows as u64)) " más recientes, y las cuentas son solo de ellas."
        },
    )
}

fn periods(found: &Invoices, span: Span) -> Html {
    let years = years(&found.items);
    let years: Vec<String> = years.iter().map(ToString::to_string).collect();
    let mut options = vec![(None, "Últimos 12 meses".to_owned())];
    options.extend(years.iter().map(|year| (Some(year.as_str()), year.clone())));
    let current = match span {
        Span::Last => None,
        Span::Year(year) => Some(year.to_string()),
    };
    html! {
        nav aria-label="Periodo" { (ui::chips("anio", current.as_deref(), &options)) }
    }
}

fn figures(pace: &Pace) -> Html {
    let noun =
        |count: u32, one: &'static str, many: &'static str| if count == 1 { one } else { many };
    let mut rows = Vec::new();
    if pace.paid() > 0 {
        rows.push((fmt::int(pace.paid()), noun(pace.paid(), "factura pagada", "facturas pagadas")));
        if !pace.value.is_zero() {
            rows.push((fmt::cop_short(pace.value), "valor de esas facturas"));
        }
    }
    if pace.unpaid > 0 {
        rows.push((
            fmt::int(pace.unpaid),
            noun(pace.unpaid, "recibida sin fecha de pago", "recibidas sin fecha de pago"),
        ));
    }
    html! { @if !rows.is_empty() { (ui::figures(rows)) } }
}

/// Each year beside the others, which says whether the body is getting better.
fn by_year(found: &Invoices) -> Html {
    let years: Vec<(i32, Pace)> =
        years(&found.items).into_iter().map(|year| (year, found.pace(Span::Year(year)))).collect();
    if years.iter().filter(|(_, pace)| pace.known()).count() < 2 {
        return html! {};
    }
    let scale = Scale::for_all(years.iter().map(|(_, pace)| pace));
    let columns = [
        Column::fit("Año"),
        Column::new("Días de espera"),
        Column::num("La mitad"),
        Column::num("Tres de cada cuatro"),
        Column::num("Facturas pagadas"),
    ];
    let days = |days: Option<u32>| num(days.map(|days| fmt::count(days, "día", "días")));
    let rows = years.iter().map(|(year, pace)| {
        vec![
            cell(html! { a href={ "?anio=" (year) } { (year) } }),
            cell(if pace.known() { strip(pace, scale) } else { few() }),
            days(pace.half()),
            days(pace.most()),
            num(Some(fmt::int(pace.paid()))),
        ]
    });
    html! {
        section {
            h2 { "Cómo ha cambiado" }
            p.muted { "Cada año tiene las facturas que pagó en él. Entre una raya y otra hay " (scale.step) " días." }
            (ui::table(columns).label("Días de espera por año").rows(rows))
        }
    }
}

fn few() -> Html {
    html! { span.muted { "Menos de " (LEAST) " facturas" } }
}

/// How the days are counted, for the pages that say how long a body takes.
pub fn method() -> Html {
    let today = time::date(time::today());
    html! {
        ul {
            li { "Los días van desde que la entidad recibió la factura hasta que la pagó, según las fechas que ella misma registró en SECOP II." }
            li { "Una factura cuenta en el periodo en que se pagó, sin importar cuándo llegó. Las que siguen sin fecha de pago se cuentan aparte, porque todavía no se sabe cuánto esperarán." }
            li { "Solo cuentan las facturas de empresas. Los pagos a personas naturales no se leen ni se muestran." }
            li { "Con menos de " (LEAST) " facturas pagadas Traza no dice cuánto tarda la entidad, porque una sola cambiaría la respuesta." }
            li { "No cuentan las rechazadas, devueltas o canceladas, las que no dicen cuándo llegaron ni las que tienen las fechas al revés. Un pago que la fuente repite se cuenta una vez." }
            li { "El año en curso tiene las facturas que pagó hasta el " (today) "." }
        }
    }
}
