//! The rows that a question gave.

use std::collections::HashSet;

use serde_json::Value;
use traza_kit::fmt;
use traza_net::lake::sql::Sort;
use traza_web::{
    Html, html,
    ui::{self, Column, cell, num},
};

use crate::query::{Answer, file::text, tables::Table};

pub(super) fn draw(answer: &Answer, tables: &[Table]) -> Html {
    let rows = answer.rows.len();
    let title = match rows {
        0 => "La consulta no encontró filas".into(),
        _ if answer.truncated => format!("Primeras {}", fmt::count(rows as i64, "fila", "filas")),
        _ => fmt::count(rows as i64, "fila", "filas"),
    };
    let plain = codes(answer, tables);
    html! {
        h2 tabindex="-1" autofocus { (title) }
        @if answer.truncated {
            p { "Hay más. Descarga el archivo para tenerlas todas, hasta 100.000." }
        }
        @if rows > 0 {
            (ui::table(answer.columns.iter().map(|column| match column.logical_type {
                Sort::Integer | Sort::Number => Column::num(&column.name),
                _ => Column::new(&column.name),
            }))
            .label("Resultado de la consulta")
            .rows(answer.rows.iter().map(|row| {
                let cells = row.iter().zip(&answer.columns).enumerate();
                cells.map(|(at, (value, column))| written(value, column.logical_type, plain.contains(&at))).collect()
            })))
        }
    }
}

/// The columns whose numbers are codes or years, which nobody writes with thousands apart.
fn codes(answer: &Answer, tables: &[Table]) -> HashSet<usize> {
    let read: HashSet<&str> =
        answer.evidence.iter().map(|proof| proof.object_id.as_str()).collect();
    let known = |name: &str| {
        let tables = tables.iter().filter(|table| read.contains(table.dataset()));
        tables.flat_map(|table| &table.columns).find(|column| column.name == name)
    };
    let years = |at: usize| {
        let values = answer.rows.iter().filter_map(|row| row[at].as_i64());
        values.clone().count() > 0 && values.into_iter().all(|value| (1900..=2100).contains(&value))
    };
    let code = |at: usize, name: &str| match known(name) {
        Some(column) => !column.counts(),
        None => years(at),
    };
    let columns = answer.columns.iter().enumerate();
    columns.filter(|(at, column)| code(*at, &column.name)).map(|(at, _)| at).collect()
}

fn written(value: &Value, sort: Sort, plain: bool) -> ui::Cell {
    match value {
        Value::Null if matches!(sort, Sort::Integer | Sort::Number) => num(None::<&str>),
        Value::Null => cell(html! { span.muted { "Vacío" } }),
        Value::Number(number) if plain => num(Some(number.to_string())),
        Value::Number(number) => num(Some(amount(number))),
        other => cell(text(other, sort)),
    }
}

/// `1.250.000,75`, with the decimals that it has and no more than six.
fn amount(number: &serde_json::Number) -> String {
    match number.as_i64() {
        Some(whole) => fmt::int(whole),
        None => {
            let written = fmt::float(number.as_f64().unwrap_or_default(), 6);
            match written.trim_end_matches('0').trim_end_matches(',') {
                "" | "-" => "0".into(),
                short if written.contains(',') => short.into(),
                _ => written,
            }
        }
    }
}
