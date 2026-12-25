//! The answer of a question as a file for a spreadsheet.

use std::io;

use serde_json::Value;
use traza_kit::{Result, choice, text::harmless};
use traza_net::lake::sql::Sort;
use traza_reports::tabular::{Cell, workbook};

use super::Answer;

choice! {
    pub enum Format { Csv = "csv" => "CSV", Excel = "xlsx" => "Excel" }
}

impl Format {
    pub const fn media_type(self) -> &'static str {
        match self {
            Self::Csv => "text/csv; charset=utf-8",
            Self::Excel => "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        }
    }

    pub fn write(self, answer: &Answer) -> Result<Vec<u8>> {
        match self {
            Self::Csv => csv(answer),
            Self::Excel => excel(answer),
        }
    }
}

/// Columns separated with a semicolon and decimals with a comma, as spreadsheets in Spanish
/// expect. The mark at the beginning tells them that the text is UTF-8.
fn csv(answer: &Answer) -> Result<Vec<u8>> {
    let mut out = csv::WriterBuilder::new().delimiter(b';').from_writer(Vec::from("\u{feff}"));
    let names = answer.columns.iter().map(|column| harmless(&column.name));
    out.write_record(names).map_err(io::Error::from)?;
    for row in &answer.rows {
        let cells = row.iter().zip(&answer.columns).map(|(value, column)| match value {
            Value::Number(number) => number.to_string().replace('.', ","),
            other => harmless(&text(other, column.logical_type)),
        });
        out.write_record(cells).map_err(io::Error::from)?;
    }
    Ok(out.into_inner().map_err(csv::IntoInnerError::into_error)?)
}

fn excel(answer: &Answer) -> Result<Vec<u8>> {
    let names = answer.columns.iter().map(|column| Cell::Text(column.name.clone()));
    let mut rows: Vec<Vec<Cell>> = vec![names.collect()];
    rows.extend(answer.rows.iter().map(|row| {
        let cells = row.iter().zip(&answer.columns);
        cells.map(|(value, column)| cell(value, column.logical_type)).collect()
    }));
    let width = |at: usize| {
        let longest = rows.iter().take(200).map(|row| match &row[at] {
            Cell::Text(text) | Cell::Number(text) => text.chars().count(),
        });
        longest.max().unwrap_or(0).clamp(8, 60) as u32 + 2
    };
    let widths: Vec<u32> = (0..answer.columns.len()).map(width).collect();
    workbook("Consulta", &widths, &rows)
}

fn cell(value: &Value, sort: Sort) -> Cell {
    match value {
        Value::Number(number) => Cell::Number(number.to_string()),
        other => Cell::Text(text(other, sort)),
    }
}

/// A value as it is written. The portal adds the first instant of a day where there is only a
/// day.
pub fn text(value: &Value, sort: Sort) -> String {
    match value {
        Value::Null => String::new(),
        Value::String(text) if sort == Sort::Date => {
            text.strip_suffix("T00:00:00.000").unwrap_or(text).replace('T', " ")
        }
        Value::String(text) => text.clone(),
        other => other.to_string(),
    }
}
