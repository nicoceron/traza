//! The table that somebody uploads or pastes, and which of its columns names the companies.

use std::collections::HashSet;

use serde::{Deserialize, Serialize};
use traza_kit::{fmt, text::excerpt};
use traza_market::companies::Asked;
use traza_reports::tabular::{Table, key};

use super::{file::NAMES as CASES, intake::MOST};

/// Columns that somebody can choose from, and letters of each cell that count.
const COLUMNS: usize = 20;
const CELL: usize = 160;

/// Words that name a column with companies.
const NAMES: [&str; 14] = [
    "razon",
    "empresa",
    "proveedor",
    "contratista",
    "tercero",
    "cliente",
    "nombre",
    "sociedad",
    "aliado",
    "comprador",
    "vendedor",
    "beneficiario",
    "entidad",
    "denominacion",
];

/// Share of tax numbers that tells what a column has, whatever its name.
const SHARE: f64 = 0.8;

#[derive(Debug, Clone, Default)]
pub struct Sheet {
    headers: Vec<String>,
    rows: Vec<Vec<String>>,
}

/// What one column says, once for each different text. It is all that the page keeps of a file
/// while somebody chooses.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Column {
    pub header: String,
    /// The first texts, one more than a review takes.
    pub texts: Vec<String>,
    pub count: usize,
    /// Rows that say the same as an earlier one, and rows that say nothing.
    pub repeated: usize,
    pub blank: usize,
}

impl Column {
    pub fn new(header: &str, written: impl IntoIterator<Item = String>) -> Self {
        let mut column = Self { header: header.to_owned(), ..Self::default() };
        let mut seen = HashSet::new();
        for text in written {
            if text.is_empty() {
                column.blank += 1;
            } else if !seen.insert(text.clone()) {
                column.repeated += 1;
            } else {
                column.count += 1;
                if column.texts.len() <= MOST {
                    column.texts.push(text);
                }
            }
        }
        column
    }

    /// What somebody has to know about the rows that are not here.
    pub fn notes(&self) -> Vec<String> {
        let rows = |count: usize| fmt::count(count as i64, "fila", "filas");
        let mut notes = Vec::new();
        if self.repeated > 0 {
            let verb = if self.repeated == 1 { "repite" } else { "repiten" };
            notes.push(format!(
                "{} {verb} una empresa que ya estaba. Cada una se revisa una sola vez.",
                rows(self.repeated)
            ));
        }
        if self.blank > 0 {
            let verb = if self.blank == 1 { "dice" } else { "dicen" };
            notes.push(format!(
                "{} no {verb} cuál empresa es y no se tienen en cuenta.",
                rows(self.blank)
            ));
        }
        notes
    }
}

/// What the name of a column says that it has.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Named {
    Nothing,
    Company,
    Number,
    Case,
}

fn named(header: &str) -> Named {
    let key = key(header);
    let mut words = key.split(' ');
    if CASES.contains(&key.as_str()) {
        Named::Case
    } else if words.clone().any(|word| word == "nit") {
        Named::Number
    } else if words.any(|word| NAMES.contains(&word)) {
        Named::Company
    } else {
        Named::Nothing
    }
}

/// Names of columns without one, as spreadsheets show them.
fn letter(at: usize) -> char {
    char::from(b'A' + u8::try_from(at % 26).unwrap_or_default())
}

/// A number as databases export it, `900123456.0`, back to how it was.
fn whole(cell: &str) -> &str {
    match cell.rsplit_once(['.', ',']) {
        Some((whole, zeros))
            if whole.len() >= 9
                && whole.bytes().all(|byte| byte.is_ascii_digit())
                && !zeros.is_empty()
                && zeros.bytes().all(|byte| byte == b'0') =>
        {
            whole
        }
        _ => cell,
    }
}

/// Whether a row names what is below it: words over a column that only has numbers.
fn over_numbers(table: &Table, at: usize) -> bool {
    let digits = |cell: &str| cell.bytes().any(|byte| byte.is_ascii_digit());
    let number = |cell: &String| digits(cell) && !cell.chars().any(char::is_alphabetic);
    let below = |column: usize| {
        let cells = table.rows.iter().skip(at + 1).filter_map(move |row| row.cells.get(column));
        cells.filter(|cell| !cell.trim().is_empty())
    };
    let mut titles = table.rows[at].cells.iter().enumerate();
    titles.any(|(column, title)| {
        let word = !title.trim().is_empty() && !digits(title);
        word && below(column).next().is_some() && below(column).all(number)
    })
}

impl Sheet {
    pub fn new(table: &Table) -> Self {
        let known = |name: &str| named(name) != Named::Nothing;
        let at = table.header(known);
        let titles = table
            .rows
            .get(at)
            .filter(|row| row.cells.iter().any(|cell| known(cell)) || over_numbers(table, at));
        let body = if titles.is_some() { &table.rows[at + 1..] } else { &table.rows[..] };
        let width = table.rows.iter().map(|row| row.cells.len()).max().unwrap_or_default();
        let cell = |cells: &[String], at: usize| {
            cells.get(at).map(|cell| excerpt(whole(cell.trim()), CELL)).unwrap_or_default()
        };
        // A column with nothing in it is not worth asking about.
        let filled = |at: &usize| body.iter().any(|row| !cell(&row.cells, *at).is_empty());
        let kept: Vec<usize> = (0..width).filter(filled).take(COLUMNS).collect();
        let title = |at: &usize| match titles.map(|row| cell(&row.cells, *at)) {
            Some(title) if !title.is_empty() => title,
            _ => format!("Columna {}", letter(*at)),
        };
        Self {
            headers: kept.iter().map(title).collect(),
            rows: body
                .iter()
                .map(|row| kept.iter().map(|at| cell(&row.cells, *at)).collect())
                .collect(),
        }
    }

    fn cells(&self, column: usize) -> impl Iterator<Item = &str> {
        let cells = self.rows.iter().filter_map(move |row| row.get(column));
        cells.map(String::as_str).filter(|cell| !cell.is_empty())
    }

    /// Whether most of a column are tax numbers of companies.
    fn numbers(&self, column: usize) -> bool {
        let written = self.cells(column).count();
        let nits =
            self.cells(column).filter(|cell| matches!(Asked::parse(cell), Ok(Asked::Nit(_))));
        written > 0 && nits.count() as f64 >= written as f64 * SHARE
    }

    fn kind(&self, column: usize) -> Named {
        let named = named(self.headers.get(column).map(String::as_str).unwrap_or_default());
        if named < Named::Number && self.numbers(column) { Named::Number } else { named }
    }

    /// The column with the companies, unless there are several that could be.
    pub fn sure(&self) -> Option<usize> {
        let best = self.best();
        let kind = self.kind(best);
        let alone = (0..self.headers.len()).filter(|at| self.kind(*at) == kind).count() == 1;
        (alone && (kind != Named::Nothing || self.headers.len() == 1)).then_some(best)
    }

    /// The column that most likely has them.
    pub fn best(&self) -> usize {
        let last = (0..self.headers.len()).rev();
        last.max_by_key(|at| self.kind(*at)).unwrap_or_default()
    }

    /// Every column, to choose from.
    pub fn columns(&self) -> Vec<Column> {
        (0..self.headers.len()).map(|at| self.column(at)).collect()
    }

    /// What to look up in each row that has something written. Where the column is empty, the
    /// name in another one serves.
    pub fn column(&self, at: usize) -> Column {
        let name = (0..self.headers.len()).find(|at| self.kind(*at) == Named::Company);
        let cell =
            |row: &Vec<String>, at: usize| row.get(at).filter(|cell| !cell.is_empty()).cloned();
        let written = self.rows.iter().filter(|row| row.iter().any(|cell| !cell.is_empty()));
        let texts =
            written.map(|row| cell(row, at).or_else(|| cell(row, name?)).unwrap_or_default());
        Column::new(self.headers.get(at).map(String::as_str).unwrap_or_default(), texts)
    }
}
