//! Pieces that several pages of the market share.

use std::time::Duration;

use rust_decimal::Decimal;
use traza_access::plan;
use traza_kit::{Error, Result, fmt, text::together, time};
use traza_net::{Access, Evidence, Lake, Via};
use traza_source::capability;
use traza_web::{
    App, Html, Req, ToHtml, html,
    ui::{self, Page, Tone},
    viewer,
};

use crate::{
    buyers::search::Search,
    contracts::{Party, Total},
    portal,
    unspsc::Class,
};

/// Rows of a long table that fit in one page.
pub const PAGE: usize = 20;

/// The rows of one numbered page, that page and how many there are. Without a plan, the pages end
/// where [`plan::rows`] says.
pub fn page_of<T>(items: &[T], wanted: Option<usize>) -> (&[T], usize, usize) {
    let items = &items[..plan::rows().unwrap_or(usize::MAX).min(items.len())];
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

/// A note that stands by itself on the page, so its title is found among the sections.
pub fn notice(tone: Tone, title: &str, body: impl ToHtml) -> Html {
    let class = if tone == Tone::Warn { "note warn" } else { "note" };
    html! { div class=(class) { h2 { (title) } div { (body) } } }
}

/// Says before anybody searches that some groups of sources are on pause.
pub fn on_pause(app: &App, groups: &[&str]) -> Html {
    let closed = groups.iter().filter_map(|group| capability::require(app, group).err());
    let closed: Vec<Error> = closed.collect();
    unread_all(&closed.iter().map(|error| ("las fuentes", error)).collect::<Vec<_>>())
}

/// Says that something could not be read, which is not the same as finding nothing. `what`
/// completes "Traza no pudo leer".
pub fn unread(error: &Error, what: &str) -> Html {
    unread_all(&[(what, error)])
}

/// The same for everything a page is missing, in as few messages as possible.
pub fn unread_all(missing: &[(&str, &Error)]) -> Html {
    told(missing, notice)
}

/// The same under the heading of a section.
pub fn unread_part(error: &Error, what: &str) -> Html {
    told(&[(what, error)], ui::note)
}

fn told(missing: &[(&str, &Error)], say: fn(Tone, &str, Html) -> Html) -> Html {
    let (paused, missing): (Vec<_>, Vec<_>) =
        missing.iter().partition(|(_, error)| portal::paused(error).is_some());
    let mut pauses: Vec<&Error> = Vec::new();
    for (_, error) in paused {
        if !pauses.iter().any(|known| portal::paused(known) == portal::paused(error)) {
            pauses.push(error);
        }
    }
    let (off, failed): (Vec<_>, Vec<_>) =
        missing.into_iter().partition(|(_, error)| portal::switched_off(error));
    let mut copies: Vec<String> = off.iter().map(|(what, _)| of(what)).collect();
    if copies.len() > 3 {
        copies = vec!["de las fuentes de esta página".into()];
    }
    let mut failures: Vec<(&Error, Vec<String>)> = Vec::new();
    for (what, error) in failed {
        match failures.iter_mut().find(|(known, _)| known.message() == error.message()) {
            Some((_, names)) => names.push((*what).to_owned()),
            None => failures.push((error, vec![(*what).to_owned()])),
        }
    }
    html! {
        @for error in pauses { (say(Tone::Warn, &pause(error), html! { p { (error.message()) } })) }
        @if !copies.is_empty() && !decides() {
            (say(Tone::Info, "Traza no está leyendo esta fuente ahora", html! {
                p { "Así que no puede responder con datos " (together(&copies, "ni")) ". Vuelve a intentarlo más tarde." }
            }))
        } @else if !copies.is_empty() {
            (say(Tone::Info, "Las consultas en vivo están apagadas", html! {
                p { "Traza no guarda todavía una copia " (together(&copies, "ni")) " en esta instalación, así que no puede responder. Enciende las consultas y repite la búsqueda." }
                div.row { (ui::small_btn("/datos", "Encender las consultas")) }
            }))
        }
        @for (error, names) in &failures {
            (say(Tone::Warn, &format!("Traza no pudo leer {}", together(names, "ni")), html! {
                p { (error.message()) @if passing(error) { " Repite la consulta en unos minutos." } }
            }))
        }
    }
}

/// Whether the person can choose where the data of this installation comes from.
fn decides() -> bool {
    viewer().is_some_and(|viewer| viewer.can("source:operate"))
}

/// What is closed, for the title over the words that whoever closed it left for everybody.
fn pause(error: &Error) -> String {
    let what = match portal::paused(error) {
        Some(capability::BUYERS) => "Las compras públicas de SECOP II",
        Some(capability::DIRECTORY) => "El registro mercantil y las empresas de Supersociedades",
        Some(capability::SCREENING) => "Las listas oficiales",
        Some(capability::SPENDING) => "Las cuentas de municipios y departamentos",
        _ => "Estas fuentes",
    };
    let how =
        if error.is("CAPABILITY_WITHDRAWN") { "ya no se consultan" } else { "están en pausa" };
    format!("{what} {how}")
}

/// The same in the one sentence that a form has room for.
pub fn explained(error: Error) -> Error {
    let Some(group) = portal::paused(&error) else { return error };
    let text = format!("{}. {}", pause(&error), error.message());
    Error::unavailable(error.code().to_owned(), text).with("capability_id", group)
}

/// Whether trying again soon makes sense and the message does not say so.
fn passing(error: &Error) -> bool {
    ["SOURCE_UNAVAILABLE", "SOURCE_INTERRUPTED", "SOURCE_RATE_LIMITED"].contains(&error.code())
}

/// `del registro mercantil`
fn of(what: &str) -> String {
    what.strip_prefix("el ").map_or_else(|| format!("de {what}"), |rest| format!("del {rest}"))
}

/// Puts the body of a page together with where its rows came from, and says at the top when a
/// source did not answer and they are from an earlier reading.
pub fn sourced<'a>(
    page: Page,
    lake: &Lake,
    evidence: impl IntoIterator<Item = &'a Evidence>,
    body: impl ToHtml,
) -> Page {
    let evidence: Vec<&Evidence> = evidence.into_iter().collect();
    let mut seen: Vec<&str> = Vec::new();
    let mut origins = Vec::new();
    for one in &evidence {
        if !seen.contains(&one.dataset.as_str()) {
            seen.push(&one.dataset);
            origins.push(portal::origin(lake, one));
        }
    }
    page.origins(origins).body(html! { (earlier(lake, &evidence)) (body) })
}

fn earlier(lake: &Lake, evidence: &[&Evidence]) -> Html {
    let old: Vec<&&Evidence> = evidence.iter().filter(|one| one.via == Via::Stale).collect();
    let Some(read) = old.iter().map(|one| one.fetched_at).min() else { return html! {} };
    let mut silent: Vec<String> = Vec::new();
    for one in &old {
        let publisher = portal::publisher(&one.dataset);
        if !silent.iter().any(|known| known == publisher) {
            silent.push(publisher.to_owned());
        }
    }
    let when = time::moment(read);
    let off = lake.net().access() == Access::Off;
    notice(
        Tone::Warn,
        "Estos datos no están al día",
        html! {
            @if off {
                p { "Las consultas en vivo están apagadas. Lo que ves se leyó el " (when) "." }
                @if decides() { div.row { (ui::small_btn("/datos", "Encender las consultas")) } }
            } @else {
                p {
                    @if silent.len() == 1 { "No respondió " } @else { "No respondieron " }
                    (together(&silent, "y")) ". Lo que ves de ahí se leyó el " (when)
                    ". Repite la consulta en unos minutos."
                }
            }
        },
    )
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

/// Categories inside an answer, to leave out what the words found by accident.
pub fn narrower(search: &Search, classes: &Result<Vec<(Class, u64)>>) -> Html {
    let Ok(classes) = classes else { return html! { span {} } };
    let chosen = search.class.as_ref().map(Class::digits);
    if classes.len() < 2 && chosen.is_none() {
        return html! { span {} };
    }
    let mut options = Vec::new();
    if chosen.is_some() {
        options.push((None, "Todas las categorías".to_owned()));
    }
    options.extend(classes.iter().take(3).map(|(class, count)| {
        (Some(class.digits()), format!("{} ({})", class.name(), fmt::int(*count)))
    }));
    if let Some((class, digits)) = search.class.as_ref().zip(chosen)
        && !options.iter().any(|(code, _)| *code == Some(digits))
    {
        options.push((Some(digits), class.name()));
    }
    ui::chips("familia", chosen, &options)
}

/// The order of a list and the others it can have. The first one is the usual.
pub fn sorting<T: Copy + PartialEq + std::fmt::Display>(
    current: T,
    all: &[T],
    label: fn(T) -> &'static str,
) -> Html {
    let link = |order: T| {
        let value = (Some(&order) != all.first()).then(|| order.to_string());
        Req::current().map(|req| req.with_param("orden", value.as_deref())).unwrap_or_default()
    };
    ui::menu(
        &format!("Orden, {}", inside(label(current))),
        html! {
            @for order in all {
                a href=(link(*order)) aria-current=[(*order == current).then_some("true")] { (label(*order)) }
            }
        },
    )
}

/// The supplier of a contract. People are never named.
pub fn seller(party: &Party) -> Html {
    html! {
        @if party.name.is_empty() { "Proveedor sin nombre en la fuente" }
        @else if let Some(nit) = &party.nit { a href={ "/suppliers/" (nit) } { (party.name) } }
        @else { (party.name) }
    }
}
