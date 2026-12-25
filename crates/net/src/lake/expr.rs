use rust_decimal::Decimal;
use traza_kit::text::fold;

use super::{company::written, query::quote};

/// A condition on rows.
#[derive(Debug, Clone, PartialEq)]
pub enum Expr {
    Compare(String, &'static str, Scalar),
    In(String, Vec<Scalar>),
    /// Contains the text, ignoring case and accents.
    Has(String, String),
    Starts(String, String),
    Null(String),
    /// The text is the number of a company, in any of its usual spellings.
    Company(String),
    Not(Box<Self>),
    All(Vec<Self>),
    Any(Vec<Self>),
}

#[derive(Debug, Clone, PartialEq)]
pub enum Scalar {
    Text(String),
    Number(Decimal),
    Flag(bool),
}

impl From<&str> for Scalar {
    fn from(value: &str) -> Self {
        Self::Text(value.into())
    }
}
impl From<String> for Scalar {
    fn from(value: String) -> Self {
        Self::Text(value)
    }
}
impl From<&String> for Scalar {
    fn from(value: &String) -> Self {
        Self::Text(value.clone())
    }
}
impl From<Decimal> for Scalar {
    fn from(value: Decimal) -> Self {
        Self::Number(value)
    }
}
impl From<i64> for Scalar {
    fn from(value: i64) -> Self {
        Self::Number(value.into())
    }
}
impl From<bool> for Scalar {
    fn from(value: bool) -> Self {
        Self::Flag(value)
    }
}
impl From<chrono::NaiveDate> for Scalar {
    fn from(value: chrono::NaiveDate) -> Self {
        Self::Text(value.format("%Y-%m-%dT00:00:00.000").to_string())
    }
}

macro_rules! comparison {
    ($($name:ident $operator:literal),+) => {$(
        pub fn $name(column: &str, value: impl Into<Scalar>) -> Expr {
            Expr::Compare(column.into(), $operator, value.into())
        }
    )+};
}
comparison!(eq "=", ne "!=", lt "<", lte "<=", gt ">", gte ">=");

pub fn between(column: &str, low: impl Into<Scalar>, high: impl Into<Scalar>) -> Expr {
    all([gte(column, low), lte(column, high)])
}
pub fn one_of<S: Into<Scalar>>(column: &str, values: impl IntoIterator<Item = S>) -> Expr {
    Expr::In(column.into(), values.into_iter().map(Into::into).collect())
}
pub fn has(column: &str, text: &str) -> Expr {
    Expr::Has(column.into(), text.into())
}
/// Contains any of the texts.
pub fn has_any<S: AsRef<str>>(column: &str, texts: impl IntoIterator<Item = S>) -> Expr {
    any(texts.into_iter().map(|text| has(column, text.as_ref())))
}
pub fn starts(column: &str, text: &str) -> Expr {
    Expr::Starts(column.into(), text.into())
}
pub fn null(column: &str) -> Expr {
    Expr::Null(column.into())
}
/// Leaves out the rows of people. A row without a number goes too.
pub fn company(column: &str) -> Expr {
    Expr::Company(column.into())
}
pub fn all(parts: impl IntoIterator<Item = Expr>) -> Expr {
    Expr::All(parts.into_iter().collect())
}
pub fn any(parts: impl IntoIterator<Item = Expr>) -> Expr {
    Expr::Any(parts.into_iter().collect())
}

impl std::ops::Not for Expr {
    type Output = Self;
    fn not(self) -> Self {
        Self::Not(Box::new(self))
    }
}

impl Scalar {
    pub(super) fn text(&self) -> String {
        match self {
            Self::Text(text) => text.clone(),
            Self::Number(number) => number.normalize().to_string(),
            Self::Flag(flag) => flag.to_string(),
        }
    }

    fn soql(&self) -> String {
        match self {
            Self::Text(text) => format!("'{}'", text.replace('\'', "''")),
            other => other.text(),
        }
    }

    fn value(&self) -> rusqlite::types::Value {
        use rust_decimal::prelude::ToPrimitive;
        match self {
            Self::Text(text) => text.clone().into(),
            Self::Number(number) => number.to_f64().unwrap_or_default().into(),
            Self::Flag(flag) => i64::from(*flag).into(),
        }
    }
}

impl Expr {
    pub(super) fn soql(&self) -> String {
        match self {
            Self::Compare(column, operator, value) => {
                format!("{column} {operator} {}", value.soql())
            }
            Self::In(column, values) if !values.is_empty() => {
                let values = values.iter().map(Scalar::soql).collect::<Vec<_>>().join(",");
                format!("{column} in({values})")
            }
            Self::In(..) => "false".into(),
            Self::Has(column, text) => {
                let tests = spellings(text)
                    .iter()
                    .map(|text| format!("upper({column}) like '%{}%'", text.replace('\'', "''")))
                    .collect::<Vec<_>>();
                if tests.len() == 1 {
                    tests[0].clone()
                } else {
                    format!("({})", tests.join(" OR "))
                }
            }
            Self::Starts(column, text) => {
                format!("starts_with({column}, '{}')", text.replace('\'', "''"))
            }
            Self::Null(column) => format!("{column} is null"),
            Self::Company(column) => written(column),
            Self::Not(inner) => format!("not({})", inner.soql()),
            Self::All(parts) => join(parts.iter().map(Self::soql), " AND "),
            Self::Any(parts) => join(parts.iter().map(Self::soql), " OR "),
        }
    }

    /// Visits every test, leaving out how they are joined.
    pub(super) fn each<'a>(&'a self, visit: &mut impl FnMut(&'a Self)) {
        match self {
            Self::Not(inner) => inner.each(visit),
            Self::All(parts) | Self::Any(parts) => {
                parts.iter().for_each(|part| part.each(visit));
            }
            test => visit(test),
        }
    }

    pub(super) fn column(&self) -> Option<&str> {
        match self {
            Self::Compare(column, ..)
            | Self::In(column, _)
            | Self::Has(column, _)
            | Self::Starts(column, _)
            | Self::Null(column)
            | Self::Company(column) => Some(column),
            Self::Not(_) | Self::All(_) | Self::Any(_) => None,
        }
    }

    pub(super) fn sql(&self, words: &[String], values: &mut Vec<rusqlite::types::Value>) -> String {
        match self {
            Self::Compare(column, operator, value) => {
                values.push(value.value());
                format!("{} {operator} ?", quote(column))
            }
            Self::In(column, options) => {
                values.extend(options.iter().map(Scalar::value));
                format!("{} IN ({})", quote(column), vec!["?"; options.len()].join(","))
            }
            Self::Has(column, text) => {
                let text = fold(text);
                let known = words.contains(column).then(|| wanted(column, &text)).flatten();
                let holds = format!("instr(fold({}), ?) > 0", quote(column));
                let Some(known) = known else {
                    values.push(text.into());
                    return holds;
                };
                values.extend([known.into(), text.into()]);
                format!("(rowid IN (SELECT rowid FROM words WHERE words MATCH ?) AND {holds})")
            }
            Self::Starts(column, text) => {
                // No letter comes after the last one of the alphabet of alphabets.
                values.extend([text.clone().into(), format!("{text}\u{10ffff}").into()]);
                let column = quote(column);
                format!("({column} >= ? AND {column} < ?)")
            }
            Self::Null(column) => format!("{} IS NULL", quote(column)),
            Self::Company(column) => format!("is_company({})", quote(column)),
            // What is not there cannot be looked up by its words.
            Self::Not(inner) => format!("NOT ({})", inner.sql(&[], values)),
            Self::All(parts) => {
                let parts: Vec<String> = parts.iter().map(|part| part.sql(words, values)).collect();
                join(parts.into_iter(), " AND ")
            }
            Self::Any(parts) => {
                let parts: Vec<String> = parts.iter().map(|part| part.sql(words, values)).collect();
                join(parts.into_iter(), " OR ")
            }
        }
    }
}

fn join(parts: impl Iterator<Item = String>, with: &str) -> String {
    let parts: Vec<String> = parts.filter(|part| !part.is_empty()).collect();
    match parts.len() {
        0 => String::new(),
        1 => parts.into_iter().next().unwrap_or_default(),
        _ => format!("({})", parts.join(with)),
    }
}

/// Rows that have every word of a text, the last of which may be only begun.
fn wanted(column: &str, text: &str) -> Option<String> {
    let words =
        text.split(|letter: char| !letter.is_alphanumeric()).filter(|word| !word.is_empty());
    let words: Vec<String> = words.map(quote).collect();
    (!words.is_empty()).then(|| format!("{} : ({}*)", quote(column), words.join(" AND ")))
}

/// Ways a Spanish text may be written in a source: as typed, without accents, and with one
/// accent per word, which is all Spanish allows. `like` wildcards are removed.
fn spellings(text: &str) -> Vec<String> {
    let clean: String = text.chars().filter(|c| !matches!(c, '%' | '_' | '\\')).collect();
    let typed = clean.trim().to_uppercase();
    let plain = fold(&typed).to_uppercase();
    let mut out = vec![plain.clone()];
    if typed != plain {
        out.push(typed);
    }
    let letters: Vec<char> = plain.chars().collect();
    if letters.len() <= 24 {
        for (index, letter) in letters.iter().enumerate() {
            let accented = match letter {
                'A' => 'Á',
                'E' => 'É',
                'I' => 'Í',
                'O' => 'Ó',
                'U' => 'Ú',
                'N' => 'Ñ',
                _ => continue,
            };
            let mut variant = letters.clone();
            variant[index] = accented;
            out.push(variant.into_iter().collect());
        }
    }
    let mut seen = std::collections::HashSet::new();
    out.retain(|text| !text.is_empty() && seen.insert(text.clone()));
    out
}
