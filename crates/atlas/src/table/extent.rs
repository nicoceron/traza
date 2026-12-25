//! Where the rows of a table are and what time they cover.

use super::{Level, Mapped, Place, Time};
use crate::{
    model::{Model, Privacy, Record},
    source::Table,
};

/// How far a town that a table names may be from what each row is about. None when it says nothing
/// of where that is.
fn distance(column: &Mapped, subject: &str) -> Option<u8> {
    let has = |word: &str| column.detail.split(' ').any(|other| other == word);
    if column.detail.is_empty() || has(subject) {
        return Some(0);
    }
    // Where someone was born or got a document is not where they are.
    if has("nacimiento") || has("expedicion") {
        return None;
    }
    // A company gets its letters in one town and works in another. A student leaves the town of
    // their school.
    Some(if has("notificacion") || has("colegio") { 2 } else { 1 })
}

pub(super) fn place(table: &Table, record: Option<&Record>, columns: &[Mapped]) -> Place {
    let subject = record.map_or("", |record| record.thing.id);
    // The nearest one, by code before by name.
    let nearest = |thing: &str| {
        let named = columns.iter().enumerate();
        let named = named.filter(|(_, column)| column.thing.is_some_and(|other| other.id == thing));
        named
            .filter_map(|(at, column)| {
                let by_name = match column.says?.id {
                    "codigo" => false,
                    "nombre" => true,
                    _ => return None,
                };
                let far = distance(column, subject)?;
                Some((far == 2, by_name, far, at))
            })
            .min()
            .map(|(.., at)| at)
    };
    let point = columns.iter().position(|column| {
        column.says.is_some_and(|says| matches!(says.id, "coordenada" | "latitud" | "geometria"))
            && column.privacy == Privacy::Open
            && distance(column, subject).is_some()
    });
    let municipality = nearest("municipio");
    let department = nearest("departamento");
    let level = municipality
        .map(|at| (Level::Municipality, at))
        .or(point.map(|at| (Level::Point, at)))
        .or(department.map(|at| (Level::Department, at)));
    if let Some((level, at)) = level {
        return Place::Column { level, at };
    }
    let code = table.meta.divipola.as_deref().filter(|code| matches!(code.len(), 2 | 5));
    // A ministry that publishes "by department" gives the address of its office in Bogotá.
    let ministry = table.meta.order.as_deref() == Some("Nacional");
    let code = code.filter(|code| !(ministry && code.starts_with("11")));
    match (table.meta.coverage.as_deref(), code) {
        (Some("Municipal"), Some(code)) => Place::Fixed(code.to_owned()),
        (Some("Departamental"), Some(code)) => Place::Fixed(code[..2].to_owned()),
        _ => Place::Country,
    }
}

/// Dates that say little of when things happened: until when the data goes, when it was loaded, what comes next.
const AROUND: &[&str] = &["corte", "actualizacion", "cargue", "reporte", "proxima", "linea"];

pub(super) fn time(
    model: &Model,
    table: &Table,
    record: Option<&Record>,
    columns: &[Mapped],
) -> Time {
    // The figures of an account are those of its cut-off day.
    let account = record.is_some_and(|record| {
        matches!(record.id, "presupuesto" | "estado_financiero" | "financiero")
    });
    let find = |wanted: &[&str], around: bool| {
        columns.iter().position(|column| {
            column.says.is_some_and(|says| wanted.contains(&says.id))
                && column.privacy == Privacy::Open
                && (around || !column.detail.split(' ').any(|word| AROUND.contains(&word)))
        })
    };
    let dated = |around| ["fecha", "periodo", "anio"].iter().find_map(|says| find(&[says], around));
    let at = dated(account)
        .or_else(|| dated(true))
        .or_else(|| find(&["fecha_inicio"], true))
        .or_else(|| find(&["fecha_fin", "semestre", "trimestre", "mes", "semana"], true));
    if columns.iter().filter(|column| column.period.is_some()).count() >= 3 {
        return Time::Columns;
    }
    if let Some(at) = at {
        return Time::Column(at);
    }
    let title = model.vocabulary.read(&table.name);
    title.iter().rev().find_map(|word| year(&word.text)).map_or(Time::Now, Time::Year)
}

fn year(word: &str) -> Option<i32> {
    word.parse().ok().filter(|year| (1950..=2035).contains(year) && word.len() == 4)
}

const MONTHS: &[&str] = &[
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
];

/// `2019`, `2019-03` or `03` when the words that qualify a measure name a period.
pub(super) fn period(detail: &str) -> Option<String> {
    let mut found = (None, None);
    for word in detail.split(' ') {
        if let Some(year) = year(word) {
            found.0.get_or_insert(year);
        } else if let Some(month) = MONTHS.iter().position(|month| *month == word) {
            found.1.get_or_insert(month + 1);
        }
    }
    match found {
        (Some(year), Some(month)) => Some(format!("{year}-{month:02}")),
        (Some(year), None) => Some(year.to_string()),
        (None, Some(month)) => Some(format!("{month:02}")),
        (None, None) => None,
    }
}
