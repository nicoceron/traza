//! Rows of an uploaded spreadsheet or delimited file, as a person sees them there.
//!
//! Every cell comes out as plain text: whole numbers without decimals, dates as `2026-12-31`.
//! A formula gives the last result the spreadsheet saved. Nothing is calculated here.

mod book;
pub(crate) mod delimited;
mod sheet;
pub mod strict;
mod workbook;

use traza_kit::{Error, Result, text::fold};

pub use sheet::{Format, Sheet};
pub use workbook::{Cell, workbook};

/// Largest file accepted.
pub const MAX_BYTES: usize = 5 * 1024 * 1024;
/// Rows with something written in them.
pub const MAX_ROWS: usize = 20_000;
pub const MAX_COLUMNS: usize = 100;
/// Longest text kept from one cell.
pub const MAX_CELL: usize = 4_000;

/// One row and the number the spreadsheet shows beside it.
#[derive(Clone, PartialEq, Eq)]
pub struct Row {
    pub number: usize,
    pub cells: Vec<String>,
}

/// The rows of one sheet that have something written, all with the same number of cells.
#[derive(Clone, Default)]
pub struct Table {
    /// Sheet the rows come from. Delimited files have none.
    pub sheet: Option<String>,
    /// Other visible sheets that also have rows.
    pub others: Vec<String>,
    pub rows: Vec<Row>,
    /// What was cut or left out while reading, in plain words.
    pub notes: Vec<String>,
}

impl Table {
    /// Position of the row with the column names: titles and logos often come before it.
    ///
    /// `known` are folded names the caller can recognize. Without any of them it is the first
    /// row as wide as most of the table and written with words.
    pub fn header(&self, known: impl Fn(&str) -> bool) -> usize {
        let candidates = self.rows.iter().take(25).enumerate();
        let recognized = |row: &Row| row.cells.iter().filter(|cell| known(&key(cell))).count();
        let best = candidates.clone().map(|(at, row)| (recognized(row), at));
        // The earliest of the rows with most recognized names.
        if let Some((count, at)) = best.max_by_key(|(count, at)| (*count, usize::MAX - at))
            && count > 0
        {
            return self.lowest_repeat(at, &recognized);
        }
        let filled = |row: &Row| row.cells.iter().filter(|cell| !cell.is_empty()).count();
        let mut widths: Vec<_> = self.rows.iter().map(filled).collect();
        widths.sort_unstable();
        let usual = widths.get(widths.len() / 2).copied().unwrap_or(1);
        let words = |row: &Row| {
            let cells = row.cells.iter().filter(|cell| !cell.is_empty());
            cells.clone().all(|cell| cell.chars().any(char::is_alphabetic))
        };
        candidates
            .into_iter()
            .find(|(_, row)| filled(row) >= usual && words(row))
            .map_or(0, |(at, _)| at)
    }

    /// Names in two rows, with some merged over both, end in the lower one, which has them all.
    fn lowest_repeat(&self, at: usize, recognized: &impl Fn(&Row) -> usize) -> usize {
        let repeats = |pair: &[Row]| {
            recognized(&pair[0]) == recognized(&pair[1])
                && pair[0].cells.iter().zip(&pair[1].cells).any(|(a, b)| !a.is_empty() && a == b)
        };
        at + self.rows[at..].windows(2).take_while(|pair| repeats(pair)).count()
    }
}

/// How a column name is compared: without accents, case or punctuation.
pub fn key(name: &str) -> String {
    fold(name)
        .split(|c: char| !c.is_alphanumeric())
        .filter(|word| !word.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

/// Reads the first sheet with rows of an Excel file, or a delimited text file.
pub fn read(bytes: &[u8], name: &str) -> Result<Table> {
    read_sheet(bytes, name, None)
}

/// Like [`read`], choosing the sheet by its name.
pub fn read_sheet(bytes: &[u8], name: &str, sheet: Option<&str>) -> Result<Table> {
    if bytes.len() > MAX_BYTES {
        return Err(too_large(
            "El archivo pesa más de 5 MB. Divídelo o quita lo que no necesitas.",
        ));
    }
    let start = bytes.trim_ascii_start();
    let mut table = if bytes.starts_with(b"PK\x03\x04") {
        book::modern(bytes, sheet)?
    } else if bytes.starts_with(&[0xd0, 0xcf, 0x11, 0xe0]) {
        book::legacy(bytes, sheet)?
    } else if start.starts_with(b"<") {
        return Err(Error::invalid(
            "SPREADSHEET_IS_A_PAGE",
            format!(
                "{name} no es un libro de Excel, es una página web con ese nombre. Ábrelo en \
                 Excel y guárdalo como .xlsx."
            ),
        ));
    } else {
        delimited::table(bytes)?
    };
    if table.rows.is_empty() {
        return Err(Error::invalid(
            "SPREADSHEET_EMPTY",
            "El archivo no tiene filas con datos. Revisa que hayas guardado los cambios.",
        ));
    }
    square(&mut table);
    Ok(table)
}

fn too_large(message: &'static str) -> Error {
    Error::invalid("SPREADSHEET_TOO_LARGE", message)
}

/// Removes columns nobody wrote in and gives every row the same number of cells.
fn square(table: &mut Table) {
    let width = table.rows.iter().map(|row| row.cells.len()).max().unwrap_or(0);
    let used: Vec<bool> = (0..width)
        .map(|at| table.rows.iter().any(|row| row.cells.get(at).is_some_and(|c| !c.is_empty())))
        .collect();
    for row in &mut table.rows {
        row.cells.resize(width, String::new());
        let mut at = 0;
        row.cells.retain(|_| {
            at += 1;
            used[at - 1]
        });
    }
}

/// Text of a cell without the invisible characters that spreadsheets and web pages leave.
fn clean(value: &str) -> String {
    let visible: String = value
        .replace("_x000D_", "")
        .replace("\r\n", "\n")
        .chars()
        .filter_map(|c| match c {
            '\r' => Some('\n'),
            '\u{a0}' | '\u{202f}' | '\u{2007}' | '\t' | '\u{b}' | '\u{c}' => Some(' '),
            '\u{ad}' | '\u{200b}'..='\u{200f}' | '\u{202a}'..='\u{202e}' => None,
            '\u{2028}' | '\u{2029}' => Some('\n'),
            '\u{2060}'..='\u{2069}' | '\u{feff}' | '\u{fffd}' => None,
            c if c.is_control() && c != '\n' => None,
            c => Some(c),
        })
        .collect();
    let lines: Vec<_> = visible.lines().map(str::trim).collect();
    lines.join("\n").trim().to_owned()
}

/// Collects rows within the limits, keeping the number each one had.
struct Collector {
    rows: Vec<Row>,
    cut: Vec<usize>,
}

impl Collector {
    fn new() -> Self {
        Self { rows: Vec::new(), cut: Vec::new() }
    }

    /// Adds a cell. `number` never goes back.
    fn cell(&mut self, number: usize, column: usize, text: &str) -> Result<()> {
        let mut text = clean(text);
        if text.is_empty() {
            return Ok(());
        }
        if column >= MAX_COLUMNS {
            return Err(too_large(
                "La hoja tiene más de 100 columnas. Deja solo las que necesitas.",
            ));
        }
        if text.chars().count() > MAX_CELL {
            text = text.chars().take(MAX_CELL).collect();
            self.cut.push(number);
        }
        if self.rows.last().is_none_or(|row| row.number != number) {
            if self.rows.len() == MAX_ROWS {
                return Err(too_large("El archivo tiene más de 20.000 filas. Divídelo en varios."));
            }
            self.rows.push(Row { number, cells: Vec::new() });
        }
        if let Some(row) = self.rows.last_mut() {
            row.cells.resize(row.cells.len().max(column + 1), String::new());
            row.cells[column] = text;
        }
        Ok(())
    }

    fn finish(self, notes: &mut Vec<String>) -> Vec<Row> {
        if let Some(first) = self.cut.first() {
            notes.push(match self.cut.len() {
                1 => format!("La fila {first} traía un texto muy largo y se recortó."),
                n => format!("{n} celdas traían textos muy largos y se recortaron."),
            });
        }
        self.rows
    }
}
