use std::fmt::Write as _;

use super::{Expr, Kind, all};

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
    /// A date without its hour.
    Day(String),
    /// First day of the month of a date.
    Month(String),
    /// First day of the year of a date.
    Year(String),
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

    /// Statement for a downloaded table, with its values. Without fields it asks for `every`
    /// column. Those in `words` have an index of their words.
    pub(super) fn sql(
        &self,
        every: &[(String, Kind)],
        words: &[String],
    ) -> (String, Vec<rusqlite::types::Value>) {
        let mut values = Vec::new();
        let fields = if self.fields.is_empty() {
            // The portal does not send its own columns, which begin with a colon, unless asked.
            let published =
                every.iter().map(|(name, _)| name).filter(|name| !name.starts_with(':'));
            published.map(|name| quote(name)).collect::<Vec<_>>().join(", ")
        } else {
            let fields = self.fields.iter().map(|(term, alias)| {
                let name = alias.clone().unwrap_or_else(|| term.name());
                format!("{} AS {}", term.sql(), quote(&name))
            });
            fields.collect::<Vec<_>>().join(", ")
        };
        let mut sql = format!("SELECT {fields} FROM data");
        if let Some(filter) = &self.filter {
            let text = filter.sql(words, &mut values);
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

    /// Columns of the table that the question needs.
    pub(super) fn needs(&self) -> Vec<&str> {
        let alias =
            |name: &str| self.fields.iter().any(|(_, alias)| alias.as_deref() == Some(name));
        let order = self.order.iter().map(|(name, _)| name.as_str()).filter(|name| !alias(name));
        let mut names: Vec<&str> = self
            .fields
            .iter()
            .map(|(term, _)| term)
            .chain(&self.group)
            .filter_map(Term::column)
            .collect();
        names.extend(order);
        if let Some(filter) = &self.filter {
            filter.each(&mut |test| names.extend(test.column()));
        }
        names
    }

    /// What the question looks for in each column that it names.
    pub(super) fn seeks(&self) -> Vec<(&str, String)> {
        let mut found = Vec::new();
        if let Some(filter) = &self.filter {
            filter.each(&mut |test| match test {
                Expr::Compare(column, "=", value) => found.push((column.as_str(), value.text())),
                Expr::In(column, values) => {
                    found.extend(values.iter().map(|value| (column.as_str(), value.text())));
                }
                _ => {}
            });
        }
        found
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
    fn column(&self) -> Option<&str> {
        match self {
            Self::Column(name)
            | Self::CountDistinct(name)
            | Self::CountFilled(name)
            | Self::Sum(name)
            | Self::Min(name)
            | Self::Max(name)
            | Self::Average(name)
            | Self::Day(name)
            | Self::Month(name)
            | Self::Year(name) => Some(name),
            Self::Count => None,
        }
    }

    fn name(&self) -> String {
        self.column().unwrap_or("count").to_owned()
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
            Self::Day(name) => format!("date_trunc_ymd({name})"),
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
            Self::Day(name) => format!("substr({}, 1, 10) || 'T00:00:00.000'", quote(name)),
            Self::Month(name) => format!("substr({}, 1, 7) || '-01T00:00:00.000'", quote(name)),
            Self::Year(name) => format!("substr({}, 1, 4) || '-01-01T00:00:00.000'", quote(name)),
        }
    }
}

pub(super) fn quote(name: &str) -> String {
    format!("\"{}\"", name.replace('"', "\"\""))
}
