//! Pieces that several pages of the market share.

use std::time::Duration;

use rust_decimal::Decimal;
use traza_kit::{Error, Result, fmt};
use traza_web::{
    Html, html,
    ui::{self, Tone},
};

use crate::{
    contracts::{Party, Total},
    portal,
};

/// Rows of a long table that fit in one page.
pub const PAGE: usize = 20;

/// The rows of one numbered page, that page and how many there are.
pub fn page_of<T>(items: &[T], wanted: Option<usize>) -> (&[T], usize, usize) {
    let pages = items.len().div_ceil(PAGE).max(1);
    let page = wanted.unwrap_or(1).clamp(1, pages);
    let start = (page - 1) * PAGE;
    (&items[start..items.len().min(start + PAGE)], page, pages)
}

/// Waits for a reading at most `patience`. The reading goes on by itself, so the next visit
/// finds it ready.
pub async fn within<T: Send + 'static>(
    patience: Duration,
    reading: impl Future<Output = Result<T>> + Send + 'static,
) -> Result<T> {
    let slow = || {
        Error::unavailable(
            "SOURCE_BUSY",
            "La fuente está tardando más de lo normal. Traza la sigue leyendo, así que vuelve a abrir esta página en un minuto.",
        )
    };
    let reading = tokio::spawn(reading);
    tokio::time::timeout(patience, reading).await.map_err(|_| slow())?.map_err(Error::internal)?
}

/// Patience for what a page is about.
pub const MAIN: Duration = Duration::from_secs(55);
/// Patience for what a page can do without.
pub const EXTRA: Duration = Duration::from_secs(6);

/// Says that something could not be read, which is not the same as finding nothing. `what`
/// completes "No se pudo leer".
pub fn unread(error: &Error, what: &str) -> Html {
    if portal::switched_off(error) {
        return ui::note(
            Tone::Info,
            "Las consultas en vivo están apagadas",
            html! {
                p { "Traza no guarda todavía una copia de " (what) " en esta instalación, así que no puede responder. Enciende las consultas y repite la búsqueda." }
                div.row { (ui::small_btn("/datos", "Encender las consultas")) }
            },
        );
    }
    ui::note(Tone::Warn, &format!("No se pudo leer {what}"), html! { p { (error.message()) } })
}

/// The sum of some contracts, with how many had no value.
pub fn worth(total: &Total, full: bool) -> Html {
    let write = if full { fmt::cop } else { fmt::cop_short };
    let missing = total.unpriced();
    html! {
        @match total.known() {
            Some(value) => (write(value)),
            None => span.muted { "Sin valor publicado" },
        }
        @if missing > 0 && total.priced > 0 {
            small { (fmt::count(missing, "contrato sin valor", "contratos sin valor")) }
        }
    }
}

/// An amount of one record.
pub fn amount(value: Option<Decimal>) -> Option<String> {
    value.map(fmt::cop)
}

/// First letter in lower case, for a name in the middle of a sentence. Acronyms stay.
pub fn inside(text: &str) -> String {
    let mut chars = text.chars();
    match (chars.next(), chars.clone().next()) {
        (Some(first), Some(second)) if !second.is_uppercase() => {
            first.to_lowercase().chain(chars).collect()
        }
        _ => text.to_owned(),
    }
}

/// First letter in upper case.
pub fn opening(text: &str) -> String {
    let mut chars = text.chars();
    chars.next().map(|first| first.to_uppercase().chain(chars).collect()).unwrap_or_default()
}

/// Text that travels as one step of an address.
pub fn step(text: &str) -> String {
    let mut out = String::new();
    for byte in text.bytes() {
        match byte {
            b'a'..=b'z' | b'A'..=b'Z' | b'0'..=b'9' | b'-' | b'_' | b'.' => out.push(byte.into()),
            _ => out.push_str(&format!("%{byte:02X}")),
        }
    }
    out
}

/// A link that leaves Traza.
pub fn outside(href: &str, text: &str) -> Html {
    html! { a href=(href) target="_blank" rel="noopener noreferrer" { (text) } }
}

/// The supplier of a contract. People are never named.
pub fn seller(party: &Party) -> Html {
    html! {
        @if party.person { "Persona natural" }
        @else if party.name.is_empty() { "Proveedor sin nombre en la fuente" }
        @else if let Some(nit) = &party.nit { a href={ "/suppliers/" (nit) } { (party.name) } }
        @else { (party.name) }
    }
}
