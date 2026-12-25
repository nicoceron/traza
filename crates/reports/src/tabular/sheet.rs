//! A table that somebody takes with them, in the format that they chose.

use std::io;

use http::header;
use traza_access::plan;
use traza_kit::{Result, choice, text::harmless, time};
use traza_web::{Caller, Response, axum::response::IntoResponse as _};

use super::workbook::{Cell, Leaf, book};

choice! {
    #[derive(Default)]
    pub enum Format {
        #[default]
        Csv = "csv" => "CSV",
        Excel = "xlsx" => "Excel",
    }
}

/// The names of the columns and the rows under them.
pub struct Sheet {
    /// Name of the sheet in the workbook.
    pub title: &'static str,
    pub names: Vec<String>,
    pub rows: Vec<Vec<Cell>>,
}

impl Sheet {
    pub fn new<S: Into<String>>(title: &'static str, names: impl IntoIterator<Item = S>) -> Self {
        Self { title, names: names.into_iter().map(Into::into).collect(), rows: Vec::new() }
    }

    /// Sends the table as a file called `traza-{name}`, and counts its rows in the plan of the
    /// workspace.
    pub fn send(&self, caller: &Caller, format: Format, name: &str) -> Result<Response> {
        caller.write(|tx| plan::download(tx, self.rows.len()))?;
        let name = format!("attachment; filename=\"traza-{name}-{}.{format}\"", time::today());
        let headers = [
            (header::CONTENT_TYPE, format.media_type().to_owned()),
            (header::CONTENT_DISPOSITION, name),
        ];
        Ok((headers, self.write(format)?).into_response())
    }

    fn write(&self, format: Format) -> Result<Vec<u8>> {
        match format {
            Format::Csv => self.csv(),
            Format::Excel => self.excel(),
        }
    }

    /// Columns separated with a semicolon and decimals with a comma, as spreadsheets in Spanish
    /// expect. The mark at the beginning tells them that the text is UTF-8.
    fn csv(&self) -> Result<Vec<u8>> {
        let mut out = csv::WriterBuilder::new().delimiter(b';').from_writer(Vec::from("\u{feff}"));
        let names = self.names.iter().map(|name| harmless(name));
        out.write_record(names).map_err(io::Error::from)?;
        for row in &self.rows {
            let cells = row.iter().map(|cell| match cell {
                Cell::Number(number) => number.replace('.', ","),
                Cell::Text(text) => harmless(text),
                Cell::Day(day) => day.to_string(),
            });
            out.write_record(cells).map_err(io::Error::from)?;
        }
        Ok(out.into_inner().map_err(csv::IntoInnerError::into_error)?)
    }

    fn excel(&self) -> Result<Vec<u8>> {
        Self::book(std::slice::from_ref(self))
    }

    /// One Excel file with all of them, without counting their rows.
    pub fn book(sheets: &[Self]) -> Result<Vec<u8>> {
        let widths: Vec<_> = sheets.iter().map(Self::widths).collect();
        let rows: Vec<_> = sheets.iter().map(Self::named).collect();
        let leaves = sheets.iter().zip(widths.iter().zip(&rows));
        let leaves = leaves.map(|(sheet, (widths, rows))| Leaf { name: sheet.title, widths, rows });
        book(&Vec::from_iter(leaves))
    }

    fn named(&self) -> Vec<Vec<Cell>> {
        let names = self.names.iter().map(|name| Cell::Text(name.clone())).collect();
        std::iter::once(names).chain(self.rows.clone()).collect()
    }

    fn widths(&self) -> Vec<u32> {
        let width = |at: usize| {
            let cells = self.rows.iter().take(200).filter_map(|row| row.get(at));
            let cells = cells.map(|cell| cell.said().chars().count());
            let longest = cells.chain([self.names[at].chars().count()]).max();
            longest.unwrap_or(0).clamp(8, 60) as u32 + 2
        };
        (0..self.names.len()).map(width).collect()
    }
}

impl Format {
    pub const fn media_type(self) -> &'static str {
        match self {
            Self::Csv => "text/csv; charset=utf-8",
            Self::Excel => "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        }
    }
}
