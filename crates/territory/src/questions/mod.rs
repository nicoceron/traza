//! Published survey figures put together the way a person reads them: one page per question and,
//! for each population, a table with the groups and places that were published side by side.
//! Two populations, two annexes or two periods never share a table.

mod names;
mod search;
mod table;

use std::sync::LazyLock;

use crate::{
    brief::care::Annex,
    estimates::{self, Estimate, folded},
};

pub use names::place;
pub use search::{about, stems};
pub use table::group;

/// A question, with every table that answers it.
pub struct Question<'a> {
    /// Short name of the question for addresses.
    pub key: String,
    pub family: &'a str,
    pub text: String,
    pub tables: Vec<Table<'a>>,
    /// Words of its text, for searches.
    folded: String,
}

/// What the columns or the rows of a table separate.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Split {
    Nothing,
    Sex,
    Age,
    Place,
}

/// Figures of one population, annex, unit and period.
pub struct Table<'a> {
    pub population: String,
    /// Who is left out of the population, when the annex says so.
    pub note: Option<String>,
    /// Which of the two annexes of the time use survey it comes from.
    pub annex: Option<Annex>,
    pub unit: &'a str,
    pub period: &'a str,
    pub split: Split,
    /// What each row is.
    pub head: &'static str,
    /// The only answer of the table, when its rows are ages or places.
    pub answer: Option<String>,
    pub columns: Vec<String>,
    pub rows: Vec<Line<'a>>,
    /// Whether rows that only say the opposite were left out.
    pub halved: bool,
}

pub struct Line<'a> {
    pub name: String,
    /// One figure per column. `None` when it was not published or not kept.
    pub cells: Vec<Option<&'a Estimate<'a>>>,
}

impl<'a> Question<'a> {
    fn new(key: String, family: &'a str, text: String, tables: Vec<Table<'a>>) -> Self {
        let folded = folded(&[&text]);
        Self { key, family, text, tables, folded }
    }

    pub fn figures(&self) -> impl Iterator<Item = &'a Estimate<'a>> + '_ {
        self.tables.iter().flat_map(Table::figures)
    }

    /// The annex its first table comes from.
    pub fn annex(&self) -> Option<Annex> {
        self.tables.first()?.annex
    }

    /// The sheet of the annex with most of its figures. Activities that are part of a larger
    /// one share its sheet.
    pub fn sheet(&self) -> &'a str {
        let mut sheets: Vec<(&str, usize)> = Vec::new();
        for figure in self.figures() {
            match sheets.iter_mut().find(|(sheet, _)| *sheet == figure.sheet()) {
                Some((_, count)) => *count += 1,
                None => sheets.push((figure.sheet(), 1)),
            }
        }
        sheets.into_iter().max_by_key(|(_, count)| *count).map_or("", |(sheet, _)| sheet)
    }
}

impl<'a> Table<'a> {
    pub fn figures(&self) -> impl Iterator<Item = &'a Estimate<'a>> + '_ {
        self.rows.iter().flat_map(|line| line.cells.iter().flatten().copied())
    }

    /// People the percentages are computed over, in thousands.
    pub fn base(&self) -> Option<f64> {
        let first = self.rows.first()?.cells.first()?.as_ref()?;
        first.denominator.as_ref()?.published_value
    }
}

/// Every question with published figures.
pub fn all() -> &'static [Question<'static>] {
    static ALL: LazyLock<Vec<Question<'static>>> = LazyLock::new(|| group(estimates::all()));
    &ALL
}

pub fn get(key: &str) -> Option<&'static Question<'static>> {
    all().iter().find(|question| question.key == key)
}
