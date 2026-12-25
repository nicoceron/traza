//! Whether a company or a person is on an official list, and how sure that is.

mod answer;
mod start;

use serde::Deserialize;
use traza_kit::{Error, Result, Str, text::together, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, redirect, ui::Tone,
};

use self::{answer::answer, start::start};
use super::{
    company::unread_directories,
    parts::{explained, notice, step},
};
use crate::{
    companies::{Asked, Described, describe, known},
    lists::{Reach, Subject, Who, check_case},
    names::{Likeness, Name},
    portal::refused,
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/screening", page)
        .form("/screening", check)
        .form("/cases/{case}/listas", in_case)
        .page("/w/{workspace}/findings/{case}", old_finding)
}

#[derive(Debug, Default, Deserialize)]
#[serde(deny_unknown_fields, default)]
struct Address {
    /// A company of the directory, by its number or by one of its descriptions.
    empresa: Option<Str<0, 160>>,
    q: Option<Str<0, 160>>,
    /// The previous application wrote these.
    candidate: Option<Str<0, 160>>,
    entity: Option<Str<0, 160>>,
    tab: Option<Str<0, 40>>,
}
unchecked!(Address);

async fn page(caller: Caller, Query(address): Query<Address>) -> Out<Page> {
    caller.require("entity:read")?;
    let company = [address.empresa, address.candidate, address.entity];
    let Some(id) = company.into_iter().flatten().find(|id| !id.is_empty()) else {
        let text = address.q.unwrap_or_default();
        let named = text.chars().any(char::is_alphabetic);
        let (name, number) = if named { (&*text, "") } else { ("", &*text) };
        return Ok(start(&caller, name, number, html! {})?);
    };
    let nit = known::nit_of(&caller.app, &id).await?;
    let known = describe(&caller.app, &nit).await?;
    let Some(subject) = Subject::company(&known.companies) else {
        let next = "Escribe también el nombre para poder comparar con todas las listas.";
        let then = known::name_then(&caller, &nit)?;
        let doubt = match &then {
            Some(_) if !known.failures.is_empty() => to_confirm(&known),
            _ => unknown(&known, next),
        };
        return Ok(start(&caller, then.as_deref().unwrap_or_default(), &nit, doubt)?);
    };
    let doubt = fewer_names(&known);
    Ok(answer(&caller, subject, &known.companies, doubt).await?)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Written {
    #[serde(default)]
    nombre: Str<0, 160>,
    #[serde(default)]
    numero: Str<0, 40>,
}
unchecked!(Written);

/// The answer comes back to the form, so that a name never stays in an address.
async fn check(caller: Caller, Form(_, form): Form<Written>) -> Out<Page> {
    caller.require("entity:read")?;
    let (mut name, mut number) = (form.nombre.as_str(), form.numero.as_str());
    if number.is_empty() && !name.chars().any(char::is_alphabetic) {
        (name, number) = ("", name);
    }
    if name.is_empty() {
        let (subject, known) = by_number(&caller, number).await?;
        let doubt = fewer_names(&known);
        return Ok(answer(&caller, subject, &known.companies, doubt).await?);
    }
    let mut subject = Subject::parse(name, Some(number)).map_err(|error: Error| {
        let field = if error.field() == Some("number") { "numero" } else { "nombre" };
        error.on(field)
    })?;
    let mut companies = Vec::new();
    let mut doubt = html! {};
    if let Some(nit) = subject.number.clone().filter(|_| subject.who == Some(Who::Company)) {
        let known = describe(&caller.app, &nit).await?;
        match Subject::company(&known.companies) {
            Some(found) => {
                doubt = html! { (other_name(name, &found)) (fewer_names(&known)) };
                let names = std::iter::once(found.name).chain(found.other_names);
                subject.other_names = names.collect();
            }
            None => doubt = unknown(&known, "Traza comparó solo el nombre que escribiste."),
        }
        companies = known.companies;
    }
    Ok(answer(&caller, subject, &companies, doubt).await?)
}

/// The company behind a number, when nobody wrote a name.
async fn by_number(caller: &Caller, number: &str) -> Result<(Subject, Described)> {
    let nit = match Asked::parse(number) {
        Ok(Asked::Nit(nit)) => nit,
        _ if number.is_empty() => return Err(refused("SCREENING_SUBJECT_REQUIRED", "nombre")),
        Err(error) if error.is("DIRECTORY_DV_INVALID") => return Err(error.on("numero")),
        // Any other number belongs to a person.
        _ => return Err(refused("SCREENING_PERSON_NAME_REQUIRED", "nombre")),
    };
    let known = describe(&caller.app, &nit).await?;
    let unknown = if known.failures.is_empty() {
        "SCREENING_NUMBER_UNKNOWN"
    } else {
        "SCREENING_NUMBER_UNREAD"
    };
    let subject = Subject::company(&known.companies).ok_or_else(|| refused(unknown, "nombre"))?;
    Ok((subject, known))
}

/// Warns when the number that was written belongs to somebody with another name.
fn other_name(name: &str, known: &Subject) -> Html {
    let asked = Name::new(name);
    let alike = std::iter::once(&known.name).chain(&known.other_names).any(|other| {
        matches!(
            asked.compare(&Name::new(other)),
            Some(Likeness::Same | Likeness::OtherForm(..) | Likeness::OtherOrder)
        )
    });
    if alike {
        return html! {};
    }
    notice(
        Tone::Warn,
        "Ese NIT aparece con otro nombre",
        html! {
            "En los directorios públicos es de " strong { (known.name) }
            ". Traza comparó los dos nombres. Confirma cuál es el correcto."
        },
    )
}

/// Warns that a directory did not answer, because the company may have another name in it.
fn fewer_names(known: &Described) -> Html {
    let unread = unread(known);
    if unread.is_empty() {
        return html! {};
    }
    notice(
        Tone::Warn,
        "Puede faltar otro nombre de esta empresa",
        html! { "Traza no pudo leer " (together(&unread, "ni")) ". Si ahí se llama de otra forma, ese nombre no se comparó con las listas." },
    )
}

/// Offers the name that a company had when this workspace opened it, because no directory can
/// say whether it still has it.
fn to_confirm(known: &Described) -> Html {
    notice(
        Tone::Warn,
        "Confirma cómo se llama la empresa",
        html! { "Traza no pudo leer " (together(&unread(known), "ni")) ". El nombre es el que tenía la última vez que la abriste." },
    )
}

/// Directories that did not answer, by the name people know.
fn unread(known: &Described) -> Vec<String> {
    unread_directories(known).into_iter().map(|(name, _)| name.to_owned()).collect()
}

/// Nobody is known under a number, which is not the same as not having been able to ask.
fn unknown(known: &Described, next: &str) -> Html {
    let unread = unread(known);
    if unread.is_empty() {
        return notice(
            Tone::Warn,
            "Ese NIT no aparece en los directorios",
            html! { (next) " Confirma que el número esté bien escrito." },
        );
    }
    notice(
        Tone::Warn,
        "Traza no sabe de quién es ese NIT",
        html! { "No pudo leer " (together(&unread, "ni")) ". " (next) },
    )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct InCase {
    revision: i64,
}
unchecked!(InCase);

/// The same check inside a case, which keeps the answers as evidence.
async fn in_case(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<InCase>,
) -> Out<Response> {
    let checked = check_case(&caller, &case, form.revision, &key, Reach::All).await;
    checked.map_err(explained)?;
    Ok(traza_cases::ui::back(&case, "verificaciones", "Listas consultadas"))
}

#[derive(Debug, Default, Deserialize)]
#[serde(deny_unknown_fields, default)]
struct Finding {
    revision: Option<i64>,
    check: Option<Str<1, 160>>,
}
unchecked!(Finding);

/// A finding used to have its own page. It is now a check of its case.
async fn old_finding(
    caller: Caller,
    Path((_, case)): Path<(String, String)>,
    Query(finding): Query<Finding>,
) -> Out<Response> {
    caller.require("case:read")?;
    let check = finding.check.map(|check| format!("#{}", step(&check))).unwrap_or_default();
    Ok(redirect(format!("/cases/{}/verificaciones{check}", step(&case))))
}
