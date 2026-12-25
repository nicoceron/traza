//! Who a company is: what each directory says, what does not fit and what nobody says.

use chrono::Datelike;
use traza_kit::{Error, fmt, nit, text::words, time};
use traza_web::{
    Html, html,
    ui::{self, Line},
};

use super::Address;
use crate::{
    ciiu,
    companies::{
        Company, Described, Directory, delivered::Delivered, directory::why_left_out, place_of,
    },
    names::sentence,
    ui::{
        parts::{notice, outside},
        suppliers::status,
    },
};

/// The facts that tell one company from another.
pub fn identity(nit: &str, known: &Described, delivered: Option<&Delivered>) -> Html {
    let first = |pick: &dyn Fn(&Company) -> Option<String>| known.companies.iter().find_map(pick);
    let registered = known.companies.iter().find(|item| item.directory == Directory::Registry);
    let since = delivered.and_then(|found| {
        found.procurement.accounts.iter().filter_map(|account| account.since).min()
    });
    let mut rows = vec![("NIT", html! { (nit::display(nit)) })];
    if let Some(company) = known.companies.first() {
        rows.push(("Registro", status(company)));
    }
    let more = [
        ("Dónde está", place_of(&known.companies)),
        (
            "Actividad principal",
            first(&|company| company.profile.activity.as_deref().map(activity)),
        ),
        (
            "Registrada desde",
            registered.and_then(|company| company.profile.registered_on).map(time::date),
        ),
        ("Proveedora del Estado desde", since.map(time::date)),
    ];
    rows.extend(more.into_iter().filter_map(|(name, value)| Some((name, html! { (value?) }))));
    ui::facts(rows)
}

/// The activity in words, with its code.
fn activity(code: &str) -> String {
    ciiu::name(code).map_or_else(|| format!("CIIU {code}"), |name| format!("{name} ({code})"))
}

/// Something that somebody should confirm. None of these is an accusation.
struct Signal {
    title: String,
    detail: Html,
}

fn signal(title: impl Into<String>, detail: impl traza_web::ToHtml) -> Signal {
    Signal { title: title.into(), detail: detail.to_html() }
}

pub fn signals(known: &Described, delivered: Option<&Delivered>) -> Html {
    let mut all = registration(known);
    all.extend(names(known));
    all.extend(delivered.into_iter().flat_map(accounts));
    html! {
        @if !all.is_empty() {
            section {
                h2 { "Qué conviene confirmar" }
                div.stack.tight {
                    @for item in &all {
                        div { (ui::line_with(Line::Review, &item.title)) div.muted { (item.detail) } }
                    }
                }
            }
        }
        (left_out(known))
    }
}

/// What the business registry says, or that it says nothing.
fn registration(known: &Described) -> Vec<Signal> {
    let mut rows = known.companies.iter().filter(|item| item.directory == Directory::Registry);
    let Some(company) = rows.next() else {
        if known.group() {
            return vec![signal(
                "Es una unión de varias empresas",
                "No tiene matrícula mercantil propia. Revisa también a cada una de las que la forman.",
            )];
        }
        let read = !known.failures.iter().any(|(directory, _)| *directory == Directory::Registry);
        if !read || !known.left_out.is_empty() {
            return Vec::new();
        }
        return vec![signal(
            "No aparece como sociedad en el registro mercantil",
            "Puede ser una entidad sin ánimo de lucro o una entidad pública, que no se registran igual. Pídele su certificado de existencia.",
        )];
    };
    let mut out = Vec::new();
    let place = company.place().unwrap_or_default();
    if company.active() == Some(false) {
        let status = company.profile.status.as_deref().unwrap_or_default().to_lowercase();
        out.push(signal(
            format!("Su matrícula mercantil aparece {status}"),
            html! { "Así la tiene la " (place) ". Pide un certificado reciente antes de contratar." },
        ));
    }
    let today = time::today();
    // The law gives until the end of March to renew.
    let due = if today.month() > 3 { today.year() } else { today.year() - 1 };
    if let Some(year) = company.profile.renewed.filter(|year| *year < due) {
        out.push(signal(
            format!("No renueva su matrícula desde {year}"),
            "Las empresas deben renovarla cada año antes del 31 de marzo.",
        ));
    }
    out
}

/// Different names under one number.
fn names(known: &Described) -> Option<Signal> {
    let mut seen: Vec<(String, String)> = Vec::new();
    for company in &known.companies {
        if seen.iter().any(|(name, _)| words(name) == words(&company.name)) {
            continue;
        }
        let when = match company.years[..] {
            [] => String::new(),
            [year] => format!(", {year}"),
            [first, .., last] => format!(", de {first} a {last}"),
        };
        seen.push((company.name.clone(), format!("{}{when}", company.directory.label())));
    }
    (seen.len() > 1).then(|| {
        signal(
            "Aparece con más de un nombre",
            html! { ul { @for (name, source) in &seen { li { strong { (name) } ", en " (source) } } } },
        )
    })
}

/// Accounts of SECOP II and contracts that do not surely belong to it.
fn accounts(found: &Delivered) -> Vec<Signal> {
    let mut out = Vec::new();
    if found.procurement.accounts.iter().any(|account| !account.own()) {
        out.push(signal(
            "Su cuenta de SECOP II aparece también con otro NIT",
            "Traza no le suma los contratos ni las ofertas de esa cuenta, porque pueden ser de la otra empresa.",
        ));
    }
    let doubtful = found.doubtful.len();
    if doubtful > 0 {
        out.push(signal(
            format!(
                "{} sin atribuir",
                fmt::count(
                    doubtful as u64,
                    "contrato de su cuenta queda",
                    "contratos de su cuenta quedan"
                )
            ),
            html! { a href="#por-aclarar" { "Ver por qué" } },
        ));
    }
    let elsewhere = found.elsewhere.as_ref().map_or(0, |found| found.contracts.len());
    if elsewhere > 0 {
        out.push(signal(
            format!(
                "{} su NIT en una cuenta que no está a su nombre",
                fmt::count(elsewhere as u64, "contrato lleva", "contratos llevan")
            ),
            html! { a href="#por-aclarar" { "Revisar" } },
        ));
    }
    out
}

/// Rows with its number that a directory has and Traza does not use.
pub fn left_out(known: &Described) -> Html {
    html! {
        @for code in known.left_out.keys() {
            (notice(ui::Tone::Warn, "Hay un registro con ese número que Traza no usa", html! {
                p { "No lo usa porque " (why_left_out(code)) "." }
            }))
        }
    }
}

/// Directories that could not be read and of which nothing is kept.
pub(in crate::ui) fn unread_directories(known: &Described) -> Vec<(&'static str, &Error)> {
    let kept =
        |directory| known.companies.iter().any(|company: &Company| company.directory == directory);
    known
        .failures
        .iter()
        .filter(|(directory, _)| !kept(*directory))
        .map(|(directory, error)| (directory.spoken(), error))
        .collect()
}

/// What each directory says, never merged.
pub fn directories(known: &Described) -> Html {
    html! {
        section {
            h2 { "Qué dice cada directorio" }
            div.stack {
                @for company in &known.companies { (description(known, company)) }
                @if known.companies.is_empty() && !known.failures.is_empty() {
                    p { "Ningún directorio se pudo leer. Su nombre viene de los contratos públicos." }
                } @else if known.companies.is_empty() {
                    p { "Ningún directorio la describe. Su nombre viene de los contratos públicos." }
                }
            }
        }
    }
}

/// The name as its directory writes it, and everything that the main description does not say
/// already.
fn description(known: &Described, company: &Company) -> Html {
    let main = known.companies.first();
    let main = main.filter(|main| main.candidate_id != company.candidate_id).map(said);
    let new = |row: &(&str, String)| !main.as_ref().is_some_and(|main| main.contains(row));
    let rows = std::iter::once(("Nombre", company.name.clone()))
        .chain(said(company).into_iter().filter(new))
        .map(|(name, value)| (name, html! { (value) }));
    let read = time::moment(company.observed_at);
    html! {
        div.stack.tight {
            h3 { (outside(&company.directory.page(), company.directory.label())) }
            (ui::facts_lines(rows))
            p.muted {
                @if known.earlier(company) { "No se pudo leer ahora. Así estaba el " (read) "." }
                @else { "Leído el " (read) "." }
            }
        }
    }
}

fn said(company: &Company) -> Vec<(&'static str, String)> {
    let profile = &company.profile;
    let years = match company.years[..] {
        [] => None,
        [year] => Some(year.to_string()),
        [first, .., last] => Some(format!("De {first} a {last}")),
    };
    let rows = [
        ("Estado", profile.status.as_deref().map(sentence)),
        ("Dónde está", company.place()),
        ("Actividad", profile.activity.as_ref().map(|code| format!("CIIU {code}"))),
        ("Tipo", profile.legal_form.as_deref().map(sentence)),
        ("Matrícula", profile.registration.clone()),
        ("Cuenta", profile.account.clone()),
        ("Desde", profile.registered_on.map(time::date)),
        ("Renovada en", profile.renewed.map(|year| year.to_string())),
        ("Años", years),
    ];
    rows.into_iter().filter_map(|(name, value)| Some((name, value?))).collect()
}

/// What this page cannot say.
pub fn limits(address: &Address) -> Html {
    html! {
        section {
            h2 { "Lo que esta página no sabe" }
            ul {
                li { "Lo que vende a empresas privadas o a personas." }
                li { "Sus contratos en SECOP I o en otros sistemas, y los firmados antes del periodo que se muestra, " (address.since()) "." }
                li { "Si cumplió bien. El valor es el que registra cada contrato, no lo que le pagaron." }
                li { "Sus dueños, sus representantes y sus estados financieros." }
            }
        }
    }
}
