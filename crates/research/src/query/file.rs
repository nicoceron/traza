//! The answer of a question as a table for a spreadsheet.

use serde_json::Value;
use traza_net::lake::sql::Sort;
use traza_reports::tabular::{Cell, Sheet};

use super::Answer;

pub fn sheet(answer: &Answer) -> Sheet {
    let mut sheet = Sheet::new("Consulta", answer.columns.iter().map(|column| &column.name));
    sheet.rows.extend(answer.rows.iter().map(|row| {
        let cells = row.iter().zip(&answer.columns);
        cells.map(|(value, column)| cell(value, column.logical_type)).collect()
    }));
    sheet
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
