use chrono::NaiveDate;
use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use traza_kit::{
    nit::{self, Nit},
    text::fold,
};

/// One row as the source wrote it. Accessors read a column without inventing anything: when
/// the text is not what was asked for, the answer is `None`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(transparent)]
pub struct Rec(Map<String, Value>);

impl Rec {
    pub fn new(map: Map<String, Value>) -> Self {
        Self(map)
    }

    pub fn raw(&self, column: &str) -> Option<&Value> {
        self.0.get(column)
    }

    pub fn into_map(self) -> Map<String, Value> {
        self.0
    }

    pub fn map(&self) -> &Map<String, Value> {
        &self.0
    }

    /// Text without surrounding spaces. Blank counts as absent.
    pub fn text(&self, column: &str) -> Option<&str> {
        let text = match self.0.get(column)? {
            Value::String(text) => text,
            Value::Object(link) => link.get("url")?.as_str()?,
            _ => return None,
        };
        Some(text.trim()).filter(|text| !text.is_empty())
    }

    /// Like [`Rec::text`], and also treats fillers such as `No Definido` as absent.
    pub fn known(&self, column: &str) -> Option<&str> {
        self.text(column).filter(|text| known(text))
    }

    pub fn string(&self, column: &str) -> Option<String> {
        self.known(column).map(str::to_owned)
    }

    pub fn decimal(&self, column: &str) -> Option<Decimal> {
        match self.0.get(column)? {
            Value::Number(number) => decimal(&number.to_string()),
            Value::String(text) => decimal(text.trim()),
            _ => None,
        }
    }

    pub fn integer(&self, column: &str) -> Option<i64> {
        use rust_decimal::prelude::ToPrimitive;
        self.decimal(column).filter(Decimal::is_integer).and_then(|value| value.to_i64())
    }

    pub fn flag(&self, column: &str) -> Option<bool> {
        match self.0.get(column)? {
            Value::Bool(flag) => Some(*flag),
            Value::String(text) => match fold(text.trim()).as_str() {
                "si" | "true" | "1" | "s" => Some(true),
                "no" | "false" | "0" | "n" => Some(false),
                _ => None,
            },
            _ => None,
        }
    }

    /// Calendar date of `2024-05-01T00:00:00.000`, `2024-05-01` or `01/05/2024`.
    pub fn date(&self, column: &str) -> Option<NaiveDate> {
        let text = self.text(column)?;
        text.get(..10)
            .and_then(|day| NaiveDate::parse_from_str(day, "%Y-%m-%d").ok())
            .or_else(|| NaiveDate::parse_from_str(text.get(..10)?, "%d/%m/%Y").ok())
    }

    pub fn nit(&self, column: &str) -> Option<Nit> {
        match self.0.get(column)? {
            Value::Number(number) => nit::parse(&number.to_string()),
            _ => nit::parse(self.text(column)?),
        }
    }
}

fn decimal(text: &str) -> Option<Decimal> {
    text.parse().ok().or_else(|| Decimal::from_scientific(text).ok())
}

/// Whether a text says something. Many official tables write fillers instead of leaving blanks.
pub fn known(text: &str) -> bool {
    let plain = fold(text.trim());
    !matches!(
        plain.trim_matches(['.', '-', ' ', '_']),
        "" | "no definido"
            | "no definida"
            | "sin definir"
            | "no aplica"
            | "n/a"
            | "na"
            | "n.a"
            | "nd"
            | "n/d"
            | "null"
            | "none"
            | "sin descripcion"
            | "sin informacion"
            | "sin dato"
            | "no registra"
            | "no reporta"
            | "no suministrado"
            | "no disponible"
            | "por definir"
            | "no provisto"
            | "no especificado"
            | "no d"
    )
}
