//! Published survey figures put together the way a person reads them: one page per question and,
//! for each population, a table with the groups and places that were published side by side.
//! Two populations, two annexes or two periods never share a table.

mod names;
mod table;

use std::sync::LazyLock;

use crate::{
    brief::care::Annex,
    estimates::{self, Estimate, folded},
};

pub use names::place;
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

    /// The words that its own text does not have.
    fn missing<'w>(&self, stems: &'w [String]) -> Vec<&'w str> {
        let own = |stem: &str| self.folded.contains(&format!(" {stem}"));
        stems.iter().map(String::as_str).filter(|stem| !own(stem)).collect()
    }

    /// How many words one of its figures is about, and how many of them are in its text.
    fn mentions(&self, stems: &[String]) -> (usize, usize) {
        let missing = self.missing(stems);
        let own = stems.len() - missing.len();
        let more = |row: &Estimate| missing.iter().filter(|stem| row.mentions(stem)).count();
        let figures =
            if missing.is_empty() { 0 } else { self.figures().map(more).max().unwrap_or(0) };
        (own + figures, own)
    }

    pub fn figures(&self) -> impl Iterator<Item = &'a Estimate<'a>> + '_ {
        self.tables.iter().flat_map(Table::figures)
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

/// Questions that have figures about some words.
pub struct Found {
    /// The ones that say more of the words in their own text go first.
    pub questions: Vec<&'static Question<'static>>,
    /// Whether they are about everything someone typed. Otherwise they are about the largest
    /// part of it that any question has.
    pub whole: bool,
    stems: Vec<String>,
}

/// Words that join others and say nothing about what someone looks for.
const JOINERS: [&str; 24] = [
    "a", "al", "con", "cual", "cuanta", "cuantas", "cuanto", "cuantos", "de", "del", "e", "el",
    "en", "la", "las", "los", "o", "para", "por", "que", "se", "un", "una", "y",
];

/// The beginning of each word to look for, so that `hoteles` finds `hotel`.
pub fn stems(typed: &[String]) -> Vec<String> {
    let stem = |word: &String| {
        let singular = word.strip_suffix("es").or_else(|| word.strip_suffix('s'));
        singular.filter(|stem| stem.len() >= 4).unwrap_or(word).to_owned()
    };
    let looked_for = typed.iter().filter(|word| !JOINERS.contains(&word.as_str()));
    let mut stems: Vec<String> = looked_for.map(stem).collect();
    if stems.is_empty() {
        // Someone may still be typing: `la` is also the beginning of `lavar`.
        stems = typed.to_vec();
    }
    stems.sort_unstable();
    stems.dedup();
    stems
}

/// Questions of one survey, or of all of them, about what someone typed.
pub fn about(typed: &[String], family: Option<&str>) -> Found {
    let stems = stems(typed);
    let asked = all().iter().filter(|question| family.is_none_or(|name| question.family == name));
    let mut found: Vec<_> = asked.map(|question| (question.mentions(&stems), question)).collect();
    let most = found.iter().map(|((all, _), _)| *all).max().unwrap_or_default();
    found.retain(|((all, _), _)| *all == most && *all > 0);
    found.sort_by_key(|((_, own), _)| std::cmp::Reverse(*own));
    Found {
        questions: found.into_iter().map(|(_, question)| question).collect(),
        whole: most == stems.len() && most > 0,
        stems,
    }
}

impl Found {
    /// The figures a case starts with: complete rows of one table for each of the first
    /// questions. Rows that count what someone typed go before the ones that only answer a
    /// question about it.
    pub fn figures(&self, questions: usize, most: usize) -> Vec<&'static Estimate<'static>> {
        let asked = &self.questions[..self.questions.len().min(questions)];
        let each = most / asked.len().max(1);
        let mut kept: Vec<&Estimate> = Vec::new();
        for question in asked {
            let exact =
                |line: &Line| line.cells.iter().flatten().any(|row| row.counts(&self.stems));
            let own = question.tables.iter().find(|table| table.rows.iter().any(exact));
            let Some(table) = own.or(question.tables.first()) else { continue };
            let before = kept.len();
            for line in table.rows.iter().filter(|line| own.is_none() || exact(line)) {
                let cells: Vec<&Estimate> = line.cells.iter().flatten().copied().collect();
                let own = kept.len() - before;
                if kept.len() + cells.len() <= most && (own == 0 || own + cells.len() <= each) {
                    kept.extend(cells);
                }
            }
        }
        kept
    }
}
