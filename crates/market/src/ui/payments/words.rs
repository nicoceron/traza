//! What the payments of a body say, in sentences.

use traza_kit::{fmt, text::capital, time};

use crate::{
    buyers::rhythm::Month,
    payments::{Invoice, Pace, Span, Wait, wait_of},
};

fn days(days: u32) -> String {
    fmt::count(days, "día", "días")
}

fn invoices(count: u32) -> String {
    fmt::count(count, "factura", "facturas")
}

/// How long the body takes, or why nobody can tell.
pub fn speed(pace: &Pace, span: Span) -> String {
    let within = span.within();
    if let (Some(half), Some(most)) = (pace.half(), pace.most()) {
        if half == most {
            return format!(
                "Tres de cada cuatro facturas que pagó {within} esperaron {} o menos.",
                days(most)
            );
        }
        return format!(
            "La mitad de las facturas que pagó {within} esperó {} o menos. Tres de cada cuatro esperaron {} o menos.",
            days(half),
            days(most)
        );
    }
    match (pace.paid(), pace.unpaid) {
        (0, 0) => format!("SECOP II no tiene facturas de empresas con esta entidad {within}."),
        (0, 1) => format!(
            "Recibió 1 factura {within} y no tiene fecha de pago, así que no se puede saber cuánto tarda."
        ),
        (0, unpaid) => format!(
            "Recibió {} {within} y ninguna tiene fecha de pago, así que no se puede saber cuánto tarda.",
            invoices(unpaid)
        ),
        (1, _) => format!("Pagó 1 factura {within}. No alcanza para decir cuánto tarda."),
        (paid, _) => format!(
            "Pagó {} {within}. Son pocas para decir cuánto tarda, porque una sola cambiaría la respuesta.",
            invoices(paid)
        ),
    }
}

/// The answer for somebody who asks how long `who` takes, with everything needed to repeat it: how
/// many invoices, of when and according to whom.
pub fn answer(pace: &Pace, who: &str) -> Option<String> {
    let (half, most) = (pace.half()?, pace.most()?);
    let (from, until) = Span::Last.bounds();
    let speed = if half == most {
        format!("tres de cada cuatro facturas en {} o menos", days(most))
    } else {
        format!(
            "la mitad de sus facturas en {} o menos y tres de cada cuatro en {} o menos",
            days(half),
            days(most)
        )
    };
    Some(format!(
        "{} pagó {speed}. Traza contó las {} de empresas que pagó entre {} y {}, con las fechas que la misma entidad registró en SECOP II.",
        capital(who),
        invoices(pace.paid()),
        Month::of(from).long(),
        Month::of(until.pred_opt().unwrap_or(until)).long(),
    ))
}

/// The invoices that nobody knows whether were paid.
pub fn unpaid(pace: &Pace) -> Option<String> {
    let oldest = pace.oldest.map(time::date);
    let when = |text: &str| oldest.as_ref().map(|day| format!("{text}{day}")).unwrap_or_default();
    match pace.unpaid {
        0 => None,
        1 => Some(format!(
            "Recibió otra{} que no tiene fecha de pago. Puede que no la haya pagado o que no haya escrito la fecha.",
            when(" el ")
        )),
        count => Some(format!(
            "Recibió otras {} que no tienen fecha de pago{}. Puede que no las haya pagado o que no haya escrito la fecha.",
            fmt::int(count),
            when(", la más antigua del ")
        )),
    }
}

/// Why an invoice is not among the ones that count.
pub fn left_out(invoice: &Invoice) -> Option<String> {
    let today = time::today();
    if wait_of(invoice, today) != Wait::Apart {
        return None;
    }
    Some(match (invoice.received, invoice.paid) {
        _ if invoice.void() => invoice.state.clone().unwrap_or_default(),
        (None, _) => "No dice cuándo la recibió".into(),
        (Some(_), Some(paid)) if paid > today => "La fecha de pago no ha llegado".into(),
        _ => "Dice que la pagó antes de recibirla".into(),
    })
}
