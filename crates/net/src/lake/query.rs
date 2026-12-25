use std::fmt::Write as _;

use rust_decimal::Decimal;
use traza_kit::text::fold;

/// A question for one table.
#[derive(Debug, Clone)]
pub struct Select {
    pub table: String,
    fields: Vec<(Term, Option<String>)>,
    pub filter: Option<Expr>,
    group: Vec<Term>,
    order: Vec<(String, bool)>,
    pub limit: u32,
    pub offset: u32,
    /// Seconds a stored answer counts as current.
    pub fresh: u64,
    /// Seconds to wait for the source.
    pub timeout: u64,
}

/// Something that can be asked for in each row.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Term {
    Column(String),
    Count,
    CountDistinct(String),
    /// Rows where the column is not empty.
    CountFilled(String),
    Sum(String),
    Min(String),
    Max(String),
    Average(String),
    /// First day of the month of a date.
    Month(String),
    /// First day of the year of a date.
    Year(String),
}

/// A condition on rows.
#[derive(Debug, Clone, PartialEq)]
pub enum Expr {
    Compare(String, &'static str, Scalar),
    In(String, Vec<Scalar>),
    /// Contains the text, ignoring case and accents.
    Has(String, String),
    Starts(String, String),
    Null(String),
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
        Self::Text(value.format("%Y-%m-%dT00:00:00").to_string())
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

impl Select {
    pub fn from(table: &str) -> Self {
        Self {
            table: table.into(),
            fields: Vec::new(),
            filter: None,
            group: Vec::new(),
            order: Vec::new(),
            limit: 100,
            offset: 0,
            fresh: 900,
            timeout: 40,
        }
    }

    #[must_use]
    pub fn columns<S: AsRef<str>>(mut self, names: impl IntoIterator<Item = S>) -> Self {
        self.fields
            .extend(names.into_iter().map(|name| (Term::Column(name.as_ref().into()), None)));
        self
    }
    /// A computed column with a name.
    #[must_use]
    pub fn field(mut self, term: Term, alias: &str) -> Self {
        self.fields.push((term, Some(alias.into())));
        self
    }
    #[must_use]
    pub fn count(self, alias: &str) -> Self {
        self.field(Term::Count, alias)
    }
    #[must_use]
    pub fn sum(self, column: &str, alias: &str) -> Self {
        self.field(Term::Sum(column.into()), alias)
    }
    #[must_use]
    pub fn filter(mut self, filter: Expr) -> Self {
        self.filter = Some(match self.filter.take() {
            Some(first) => all([first, filter]),
            None => filter,
        });
        self
    }
    #[must_use]
    pub fn filter_if(self, filter: Option<Expr>) -> Self {
        match filter {
            Some(filter) => self.filter(filter),
            None => self,
        }
    }
    #[must_use]
    pub fn group<S: AsRef<str>>(mut self, names: impl IntoIterator<Item = S>) -> Self {
        self.group.extend(names.into_iter().map(|name| Term::Column(name.as_ref().into())));
        self
    }
    /// Groups by a computed term, and returns it under `alias`.
    #[must_use]
    pub fn group_term(mut self, term: Term, alias: &str) -> Self {
        self.group.push(term.clone());
        self.field(term, alias)
    }
    #[must_use]
    pub fn asc(mut self, name: &str) -> Self {
        self.order.push((name.into(), true));
        self
    }
    #[must_use]
    pub fn desc(mut self, name: &str) -> Self {
        self.order.push((name.into(), false));
        self
    }
    #[must_use]
    pub fn limit(mut self, limit: u32) -> Self {
        self.limit = limit.min(50_000);
        self
    }
    #[must_use]
    pub fn offset(mut self, offset: u32) -> Self {
        self.offset = offset;
        self
    }
    #[must_use]
    pub fn fresh(mut self, seconds: u64) -> Self {
        self.fresh = seconds;
        self
    }
    #[must_use]
    pub fn timeout(mut self, seconds: u64) -> Self {
        self.timeout = seconds;
        self
    }

    /// Query parameters for the portal.
    pub fn soql(&self) -> Vec<(String, String)> {
        let mut out = Vec::new();
        let mut push = |name: &str, value: String| out.push((name.to_owned(), value));
        if !self.fields.is_empty() {
            let fields = self.fields.iter().map(|(term, alias)| {
                let term = term.soql();
                alias.as_ref().map_or(term.clone(), |alias| format!("{term} as {alias}"))
            });
            push("$select", fields.collect::<Vec<_>>().join(","));
        }
        if let Some(filter) = self.filter.as_ref().map(Expr::soql).filter(|text| !text.is_empty()) {
            push("$where", filter);
        }
        if !self.group.is_empty() {
            push("$group", self.group.iter().map(Term::soql).collect::<Vec<_>>().join(","));
        }
        if !self.order.is_empty() {
            push("$order", self.ordering(|name| name.to_owned()));
        }
        push("$limit", self.limit.to_string());
        if self.offset > 0 {
            push("$offset", self.offset.to_string());
        }
        out
    }

    /// The question as one readable line, stored as evidence.
    pub fn text(&self) -> String {
        self.soql()
            .iter()
            .map(|(name, value)| format!("{name}={value}"))
            .collect::<Vec<_>>()
            .join("&")
    }

    /// Statement for a downloaded table, with its values.
    pub(super) fn sql(&self) -> (String, Vec<rusqlite::types::Value>) {
        let mut values = Vec::new();
        let fields = if self.fields.is_empty() {
            "*".to_owned()
        } else {
            let fields = self.fields.iter().map(|(term, alias)| {
                let name = alias.clone().unwrap_or_else(|| term.name());
                format!("{} AS {}", term.sql(), quote(&name))
            });
            fields.collect::<Vec<_>>().join(", ")
        };
        let mut sql = format!("SELECT {fields} FROM data");
        if let Some(filter) = &self.filter {
            let text = filter.sql(&mut values);
            if !text.is_empty() {
                let _ = write!(sql, " WHERE {text}");
            }
        }
        if !self.group.is_empty() {
            let group = self.group.iter().map(Term::sql).collect::<Vec<_>>().join(", ");
            let _ = write!(sql, " GROUP BY {group}");
        }
        if !self.order.is_empty() {
            let _ = write!(sql, " ORDER BY {}", self.ordering(quote));
        }
        let _ = write!(sql, " LIMIT {} OFFSET {}", self.limit, self.offset);
        (sql, values)
    }

    fn ordering(&self, name: impl Fn(&str) -> String) -> String {
        self.order
            .iter()
            .map(|(column, up)| format!("{} {}", name(column), if *up { "ASC" } else { "DESC" }))
            .collect::<Vec<_>>()
            .join(", ")
    }
}

impl Term {
    fn name(&self) -> String {
        match self {
            Self::Column(name)
            | Self::CountDistinct(name)
            | Self::CountFilled(name)
            | Self::Sum(name)
            | Self::Min(name)
            | Self::Max(name)
            | Self::Average(name)
            | Self::Month(name)
            | Self::Year(name) => name.clone(),
            Self::Count => "count".into(),
        }
    }

    fn soql(&self) -> String {
        match self {
            Self::Column(name) => name.clone(),
            Self::Count => "count(*)".into(),
            Self::CountDistinct(name) => format!("count(distinct {name})"),
            Self::CountFilled(name) => format!("count({name})"),
            Self::Sum(name) => format!("sum({name})"),
            Self::Min(name) => format!("min({name})"),
            Self::Max(name) => format!("max({name})"),
            Self::Average(name) => format!("avg({name})"),
            Self::Month(name) => format!("date_trunc_ym({name})"),
            Self::Year(name) => format!("date_trunc_y({name})"),
        }
    }

    fn sql(&self) -> String {
        match self {
            Self::Column(name) => quote(name),
            Self::Count => "count(*)".into(),
            Self::CountDistinct(name) => format!("count(DISTINCT {})", quote(name)),
            Self::CountFilled(name) => format!("count({})", quote(name)),
            Self::Sum(name) => format!("sum({})", quote(name)),
            Self::Min(name) => format!("min({})", quote(name)),
            Self::Max(name) => format!("max({})", quote(name)),
            Self::Average(name) => format!("avg({})", quote(name)),
            Self::Month(name) => format!("substr({}, 1, 7) || '-01T00:00:00.000'", quote(name)),
            Self::Year(name) => format!("substr({}, 1, 4) || '-01-01T00:00:00.000'", quote(name)),
        }
    }
}

impl Scalar {
    fn soql(&self) -> String {
        match self {
            Self::Text(text) => format!("'{}'", text.replace('\'', "''")),
            Self::Number(number) => number.normalize().to_string(),
            Self::Flag(flag) => flag.to_string(),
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
    fn soql(&self) -> String {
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
            Self::Not(inner) => format!("not({})", inner.soql()),
            Self::All(parts) => join(parts.iter().map(Self::soql), " AND "),
            Self::Any(parts) => join(parts.iter().map(Self::soql), " OR "),
        }
    }

    fn sql(&self, values: &mut Vec<rusqlite::types::Value>) -> String {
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
                values.push(fold(text).into());
                format!("instr(fold({}), ?) > 0", quote(column))
            }
            Self::Starts(column, text) => {
                values.push(text.clone().into());
                values.push(text.clone().into());
                format!("substr({}, 1, length(?)) = ?", quote(column))
            }
            Self::Null(column) => format!("{} IS NULL", quote(column)),
            Self::Not(inner) => format!("NOT ({})", inner.sql(values)),
            Self::All(parts) => {
                let parts: Vec<String> = parts.iter().map(|part| part.sql(values)).collect();
                join(parts.into_iter(), " AND ")
            }
            Self::Any(parts) => {
                let parts: Vec<String> = parts.iter().map(|part| part.sql(values)).collect();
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

pub(super) fn quote(name: &str) -> String {
    format!("\"{}\"", name.replace('"', "\"\""))
}
