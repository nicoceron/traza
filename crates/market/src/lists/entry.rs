//! The one shape every list is stored in, whatever format its source publishes.

use chrono::NaiveDate;
use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use traza_kit::{Error, Result, choice, text::words};
use traza_net::{Rec, lake::Kind};

use crate::names::Name;

choice! {
    /// Whom a record is about.
    pub enum Who {
        Company = "company" => "Empresa u organización",
        Person = "person" => "Persona",
    }
}

choice! {
    /// How much a list trusts one of the names it gives.
    pub enum Trust {
        Main = "main" => "Nombre principal",
        Strong = "strong" => "Otro nombre",
        Weak = "weak" => "Otro nombre, poco confiable",
    }
}

/// One name of one record. A record with three names is stored as three entries.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Entry {
    /// Identifier of the record at its source.
    pub record: String,
    pub name: String,
    pub trust: Trust,
    /// Name the list puts first for this record.
    pub main_name: String,
    /// How the source calls the other name, such as `aka` or `Good`.
    pub alias_kind: Option<String>,
    pub who: Option<Who>,
    /// Digits of a Colombian tax number or identity document, without the check digit.
    pub number: Option<String>,
    /// Account of the company in SECOP II, for the list that gives nothing else.
    pub account: Option<String>,
    pub reason: Option<String>,
    pub authority: Option<String>,
    /// What the source says about the state of the decision.
    pub status: Option<String>,
    pub country: Option<String>,
    /// Date as the source writes it.
    pub since: Option<String>,
    pub until: Option<NaiveDate>,
    /// Colombian pesos.
    pub amount: Option<Decimal>,
    pub reference: Option<String>,
    pub version: Option<String>,
    pub url: Option<String>,
}

const TEXT: [&str; 18] = [
    "record",
    "name",
    "trust",
    "main_name",
    "alias_kind",
    "who",
    "number",
    "account",
    "reason",
    "authority",
    "status",
    "country",
    "since",
    "reference",
    "version",
    "url",
    "plain",
    "sorted",
];

impl Entry {
    pub fn new(record: impl Into<String>, name: impl Into<String>) -> Self {
        let name = name.into();
        Self {
            record: record.into(),
            trust: Trust::Main,
            main_name: name.clone(),
            name,
            alias_kind: None,
            who: None,
            number: None,
            account: None,
            reason: None,
            authority: None,
            status: None,
            country: None,
            since: None,
            until: None,
            amount: None,
            reference: None,
            version: None,
            url: None,
        }
    }

    /// The same record under another of its names.
    pub fn also(&self, name: impl Into<String>, trust: Trust, kind: Option<String>) -> Self {
        Self { name: name.into(), trust, alias_kind: kind, ..self.clone() }
    }

    /// The name in the order it is said. Some lists write people as `SURNAME, Given`.
    pub fn spoken(&self) -> String {
        match self.name.split_once(',') {
            Some((last, first)) if self.who == Some(Who::Person) => {
                format!("{} {}", first.trim(), last.trim())
            }
            _ => self.name.clone(),
        }
    }

    pub fn since_date(&self) -> Option<NaiveDate> {
        day(self.since.as_deref()?)
    }

    pub(super) fn columns() -> Vec<(String, Kind)> {
        let text = TEXT.map(|name| (name.to_owned(), Kind::Text));
        text.into_iter()
            .chain([("until".into(), Kind::Date), ("amount".into(), Kind::Number)])
            .collect()
    }

    /// The stored row. `plain` is the whole name and `sorted` its words in any order without
    /// the legal form, so that both can be found with an index.
    pub(super) fn row(&self) -> Result<Map<String, Value>> {
        let Value::Object(mut row) = serde_json::to_value(self)? else {
            return Err(Error::internal("a list entry is an object"));
        };
        let spoken = self.spoken();
        row.insert("plain".into(), words(&spoken).join(" ").into());
        row.insert("sorted".into(), Name::new(&spoken).word_key().into());
        Ok(row)
    }

    pub(super) fn read(row: &Rec) -> Result<Self> {
        Ok(serde_json::from_value(Value::Object(row.map().clone()))?)
    }
}

/// A date in any of the forms these sources use: `2024-03-01`, `01-MAR-2024` or `01/03/2024`.
pub fn day(text: &str) -> Option<NaiveDate> {
    let short = text.trim().get(..10).unwrap_or(text);
    let read = |text: &str, form: &str| NaiveDate::parse_from_str(text, form).ok();
    read(short, "%Y-%m-%d")
        .or_else(|| read(short, "%d/%m/%Y"))
        .or_else(|| read(text.trim(), "%d-%b-%Y"))
}
