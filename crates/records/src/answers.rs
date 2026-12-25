//! Compares what someone wrote with what the form asks.

use std::{fmt, sync::LazyLock};

use chrono::NaiveDate;
use regex::Regex;
use traza_kit::{Error, Result};

use crate::{
    portal::{Answers, PortalFile},
    template::{AnswerKind, Asked, Requirements},
};

/// Something missing or wrong, and where.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Problem {
    pub key: String,
    pub code: &'static str,
}

impl fmt::Display for Problem {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}:{}", self.key, self.code)
    }
}

/// Refuses a draft with things nobody asked for. What is only missing can wait.
pub(crate) fn admit(asked: &Requirements, answers: &Answers) -> Result<()> {
    for (key, value) in &answers.values {
        let field = asked.fields.iter().find(|field| field.field_id == *key).ok_or_else(|| {
            Error::invalid(
                "KYB_FIELD_NOT_REQUESTED",
                "Una de las respuestas no hace parte del formulario.",
            )
        })?;
        if value.chars().count() > field.max_length {
            let most = traza_kit::fmt::int(field.max_length as i64);
            return Err(Error::invalid(
                "KYB_FIELD_TOO_LONG",
                format!("La respuesta a «{}» admite hasta {most} caracteres.", field.label),
            )
            .on(key.as_str()));
        }
    }
    let table = &answers.ownership;
    let owners = !table.parties.is_empty()
        || !table.holdings.is_empty()
        || answers.ownership_as_of.is_some();
    if owners && !asked.request_ownership {
        return Err(Error::invalid(
            "KYB_OWNERSHIP_NOT_REQUESTED",
            "Este formulario no pregunta por los dueños.",
        ));
    }
    Ok(())
}

/// Everything that keeps these answers from being handed in, in the order of the form.
pub(crate) fn problems(
    asked: &Requirements,
    answers: &Answers,
    files: &[PortalFile],
) -> Vec<Problem> {
    let problem = |key: &str, code| Problem { key: key.into(), code };
    let unknown =
        answers.values.keys().filter(|key| !asked.fields.iter().any(|f| f.field_id == **key));
    let mut found: Vec<_> = unknown.map(|key| problem(key, "FIELD_NOT_REQUESTED")).collect();
    for field in &asked.fields {
        let value = answers.values.get(&field.field_id).map_or("", |value| value.as_str());
        if let Some(code) = wrong(field, value) {
            found.push(problem(&field.field_id, code));
        }
    }
    for wanted in &asked.documents {
        let sent = || files.iter().filter(|file| file.requirement_key == wanted.document_key);
        let code = if sent().any(|file| file.state == "infected") {
            Some("DOCUMENT_INFECTED")
        } else if wanted.required && sent().next().is_none() {
            Some("DOCUMENT_REQUIRED")
        } else if sent().count() > wanted.max_files {
            Some("DOCUMENT_TOO_MANY")
        } else {
            None
        };
        found.extend(code.map(|code| problem(&wanted.document_key, code)));
    }
    if asked.request_ownership {
        if answers.ownership.holdings.is_empty() {
            found.push(problem("ownership", "OWNERSHIP_REQUIRED"));
        }
        if answers.ownership_as_of.is_none() {
            found.push(problem("ownership", "OWNERSHIP_AS_OF_REQUIRED"));
        }
    }
    found
}

/// A number as people write it here: `1250000`, `12.5`, `$ 1.250.000,50`. It stays as written.
static NUMBER: LazyLock<Regex> = LazyLock::new(|| {
    let plain = r"[0-9]+(?:[.,][0-9]+)?";
    let grouped = r"[1-9][0-9]{0,2}(?:\.[0-9]{3})+(?:,[0-9]+)?";
    Regex::new(&format!(r"^(?:\$ ?)?-?(?:{plain}|{grouped})$")).expect("a valid pattern")
});

fn wrong(field: &Asked, value: &str) -> Option<&'static str> {
    if value.is_empty() {
        return field.required.then_some("FIELD_REQUIRED");
    }
    if value.chars().count() > field.max_length {
        return Some("FIELD_TOO_LONG");
    }
    match field.kind {
        AnswerKind::Choice if !field.choices.iter().any(|choice| **choice == *value) => {
            Some("FIELD_CHOICE_INVALID")
        }
        AnswerKind::Date => {
            let date = NaiveDate::parse_from_str(value, "%Y-%m-%d");
            let exact = date.is_ok_and(|date| date.to_string() == value);
            (!exact).then_some("FIELD_DATE_INVALID")
        }
        AnswerKind::Number if !NUMBER.is_match(value) => Some("FIELD_NUMBER_INVALID"),
        AnswerKind::Text | AnswerKind::Identifier if value.contains('\n') => {
            Some("FIELD_SINGLE_LINE")
        }
        _ => None,
    }
}
