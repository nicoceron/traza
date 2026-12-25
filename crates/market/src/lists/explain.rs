//! Why a record of a list may be the subject and why it may not, in plain words.

use traza_kit::{text::fold, time};

use super::{
    Compares, List,
    countries::spanish,
    entry::{Entry, Trust, Who},
    screen::{Hit, Link, Subject, shown},
};
use crate::{
    contracts::is_company,
    names::{Difference, Likeness},
};

/// Said of a record that is tied to a company only by an account that others also hold.
pub(super) const SHARED_ACCOUNT: &str =
    "Esa cuenta aparece también con otro NIT, así que puede ser de la otra empresa.";

/// What a list was compared by.
pub(super) fn compared(list: &List, subject: &Subject, accounts: bool) -> &'static str {
    match (list.compares, subject.number.is_some()) {
        (Compares::Number, true) => "Por número y por nombre",
        (Compares::Number, false) => "Solo por nombre, porque no escribiste un número",
        (Compares::SomeNumbers, _) => "Por nombre, y por número cuando la lista lo trae",
        (Compares::Account, _) if accounts => "Por su cuenta en SECOP II y por nombre",
        (Compares::Account, _) => "Solo por nombre, porque no se conoce su cuenta en SECOP II",
        (Compares::Name, _) => "Solo por nombre, la lista no trae números",
    }
}

/// What tells the subject apart in a list. Answers found by different means say nothing about
/// what changed in the list between them.
pub(super) fn means(list: &List, subject: &Subject, accounts: bool) -> &'static str {
    match (list.compares, subject.number.is_some()) {
        (Compares::Number | Compares::SomeNumbers, true) => "number",
        (Compares::Account, _) if accounts => "account",
        _ => "name",
    }
}

/// A record with everything that speaks for and against it.
pub(super) fn hit(
    subject: &Subject,
    link: Link,
    likeness: Option<(usize, Likeness)>,
    account: Option<bool>,
    mut entry: Entry,
) -> Hit {
    let mut why = Vec::new();
    let mut against = Vec::new();
    match link {
        Link::Number => why.push(number(&entry)),
        Link::Account => why.push("Es una cuenta de esta empresa en SECOP II.".to_owned()),
        _ => {}
    }
    match &likeness {
        Some((index, likeness)) => {
            name(&entry, likeness, &mut why, &mut against);
            if let Some(other) =
                index.checked_sub(1).and_then(|index| subject.other_names.get(index))
            {
                why.push(format!("Se comparó con otro nombre suyo en los directorios, {other}."));
            }
        }
        None => against.push(format!("En la lista se llama {}.", entry.name)),
    }
    if entry.trust != Trust::Main && entry.name != entry.main_name {
        why.push(format!("Es otro nombre que la lista le da a {}.", entry.main_name));
    }
    if entry.trust == Trust::Weak {
        against.push("La propia lista dice que ese nombre no basta para identificar.".to_owned());
    }
    identity(subject, link, account, &entry, &mut against);
    circumstances(&entry, &mut why, &mut against);
    entry.number = entry.number.as_deref().map(shown);
    Hit { link, entry, why, against }
}

fn number(entry: &Entry) -> String {
    let digits = entry.number.as_deref().unwrap_or_default();
    if is_company(digits) {
        format!("Tiene el mismo NIT, {}.", shown(digits))
    } else {
        "Tiene el mismo número de documento.".to_owned()
    }
}

fn name(entry: &Entry, likeness: &Likeness, why: &mut Vec<String>, against: &mut Vec<String>) {
    match likeness {
        Likeness::Same => why.push("Se llama igual.".to_owned()),
        Likeness::OtherOrder => why.push("Tiene las mismas palabras en otro orden.".to_owned()),
        Likeness::OtherForm(asked, found) => {
            why.push("Se llama igual, sin contar el tipo de sociedad.".to_owned());
            against.push(match (asked, found) {
                (Some(asked), Some(found)) => format!("En la lista es {found} y buscaste {asked}."),
                (None, Some(found)) => {
                    format!("En la lista es {found}, y no dijiste qué sociedad es.")
                }
                _ => "La lista no dice qué tipo de sociedad es.".to_owned(),
            });
        }
        Likeness::Near(difference) => {
            if !difference.shared.is_empty() {
                why.push(format!("Comparten {}.", quoted(&difference.shared)));
            }
            differences(entry, difference, against);
        }
    }
}

fn differences(entry: &Entry, difference: &Difference, against: &mut Vec<String>) {
    if let Some((asked, found)) = &difference.spelled {
        against.push(format!("Buscaste «{asked}» y en la lista dice «{found}»."));
    }
    if !difference.extra.is_empty() {
        against.push(format!("En la lista también dice {}.", quoted(&difference.extra)));
    }
    if !difference.missing.is_empty() {
        let missing = quoted(&difference.missing);
        let what =
            if entry.who == Some(Who::Person) { "En la lista no aparece" } else { "Le falta" };
        against.push(format!("{what} {missing}."));
    }
}

/// `«uno», «dos» y «tres»`
fn quoted(words: &[String]) -> String {
    let words: Vec<String> = words.iter().map(|word| format!("«{word}»")).collect();
    match words.split_last() {
        Some((last, rest)) if !rest.is_empty() => format!("{} y {last}", rest.join(", ")),
        _ => words.join(""),
    }
}

/// What the numbers, or their absence, say about whether it is the same one.
fn identity(
    subject: &Subject,
    link: Link,
    account: Option<bool>,
    entry: &Entry,
    against: &mut Vec<String>,
) {
    if matches!(link, Link::Number | Link::Account) {
        return;
    }
    match (&subject.number, &entry.number) {
        (Some(_), Some(other)) if is_company(other) => {
            against.push(format!("Tiene otro NIT, {}.", shown(other)));
        }
        (Some(_), Some(other)) => {
            against.push(format!("Tiene otro documento, terminado en {}.", &shown(other)[3..]));
        }
        (Some(_), None) if account == Some(false) => {
            against.push("Es otra cuenta de SECOP II.".to_owned());
        }
        (Some(_), None) => {
            against.push("La lista no trae su número, así que solo coincide el nombre.".to_owned());
        }
        (None, _) => {
            against.push("No diste un número, así que solo coincide el nombre.".to_owned());
        }
    }
    match (subject.who, entry.who) {
        (Some(Who::Company), Some(Who::Person)) => {
            against.push("En la lista es una persona y buscaste una empresa.".to_owned());
        }
        (Some(Who::Person), Some(Who::Company)) => {
            against.push("En la lista es una empresa y buscaste una persona.".to_owned());
        }
        _ => {}
    }
}

fn circumstances(entry: &Entry, why: &mut Vec<String>, against: &mut Vec<String>) {
    if let Some(country) = &entry.country {
        if !fold(country).contains("colombia") {
            against.push(format!("La lista la ubica en {}.", spanish(country)));
        } else if entry.authority.is_none() {
            why.push("La lista la ubica en Colombia.".to_owned());
        }
    }
    if let Some(until) = entry.until.filter(|until| *until < time::today()) {
        against.push(format!("La sanción terminó el {}.", time::date(until)));
    }
    if entry.status.as_deref().is_some_and(|status| !fold(status).starts_with("confirmad")) {
        let status = entry.status.as_deref().unwrap_or_default().to_lowercase();
        against.push(format!("La entidad la tiene como «{status}», no como confirmada."));
    }
}

/// Why an answer is not complete, by the code it carries.
pub fn gap(code: &str) -> &'static str {
    match code {
        "LIST_COPY_OLD" => "La copia tiene más de una semana, así que no prueba que hoy no esté.",
        "LIST_CUT" => "La fuente entregó solo una parte de la lista.",
        "UN_ENTITY_SCHEMA_PARTIAL" => "Algunos registros de la lista no se pudieron leer.",
        _ => "No se pudieron leer los otros nombres que da la lista.",
    }
}

/// Why a list was not consulted, and what is left to do.
pub fn unread(list: &str, code: &str, message: &str) -> String {
    match code {
        "SOURCE_NOT_ALLOWED" | "UN_MANUAL_REVIEW_REQUIRED" if list == "UN_SECURITY_COUNCIL" => {
            "Traza no tiene permiso confirmado para leer esta lista de forma automática.".into()
        }
        "SOURCE_NOT_ALLOWED" => "Esta lista no está activada en esta instalación.".into(),
        "LIVE_DATA_OFF" | "BULK_LOCKED" => {
            "Las consultas en vivo están apagadas y no hay una copia guardada.".into()
        }
        "" => "La fuente no respondió.".into(),
        _ if message.is_empty() => "La fuente no respondió.".into(),
        _ => message.to_owned(),
    }
}
