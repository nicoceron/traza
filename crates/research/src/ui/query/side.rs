//! What helps to write a question: the ones already saved, the tables with their columns, and
//! the functions that only exist here.

use traza_kit::{fmt, time};
use traza_web::{Html, html, ui};

use super::{super::address, PATH};
use crate::query::{saved::Saved, tables::Table};

/// Functions that SQLite does not have, or has with another name.
const OURS: [(&str, &str); 8] = [
    ("nit(columna)", "El NIT sin puntos ni dígito de verificación, para cruzar dos tablas"),
    ("contains(columna, 'aseo')", "Si un texto tiene otro, sin fijarse en tildes ni mayúsculas"),
    ("fold(columna)", "El texto en minúsculas y sin tildes"),
    ("columna REGEXP 'patrón'", "Si un texto cumple una expresión regular"),
    ("median(columna)", "El valor de la mitad"),
    ("percentile(columna, 90)", "El valor que deja debajo al 90 % de las filas"),
    ("stddev(columna)", "La desviación estándar, y su cuadrado con variance"),
    ("strftime('%Y', fecha)", "El año de una fecha, y con '%m' el mes"),
];

pub(super) fn saved(all: &[Saved], open: Option<&Saved>) -> Html {
    html! {
        @if !all.is_empty() {
            section {
                h2 { "Guardadas" }
                ul role="list" {
                    @for saved in all {
                        @let here = open.is_some_and(|open| open.query_id == saved.query_id);
                        li {
                            a href={ (PATH) "/" (saved.query_id) } aria-current=[here.then_some("page")] { (saved.title) }
                        }
                    }
                }
                @if let Some(open) = open {
                    (ui::button_dialog("borrar-consulta", "Borrar esta consulta", "small quiet"))
                    (ui::dialog("borrar-consulta", "Borrar la consulta", ui::form(&format!("{PATH}/{}/borrar", open.query_id), html! {
                        p { "«" (open.title) "» se borra para todas las personas de tu espacio." }
                        div.row { button.btn.danger type="submit" { "Borrar" } }
                    })))
                }
            }
        }
    }
}

pub(super) fn tables(all: &[Table]) -> Html {
    html! {
        section {
            h2 { "Tablas" }
            p { "Abre una y elige un nombre para escribirlo en la consulta." }
            div { @for table in all { (ui::more(&table.title, one(table))) } }
        }
    }
}

fn one(table: &Table) -> Html {
    html! {
        div.stack.tight {
            (write(&table.name))
            p {
                @if let Some(row) = table.row { "Cada fila es " (row) ". " }
                @if table.companies { "Solo están las de empresas. " }
                (size(table))
            }
            p { a href=(address(PATH, [("sql", table.example())])) { "Empezar con un ejemplo" } }
            ul.names {
                @for column in &table.columns {
                    li {
                        (write(&column.name))
                        span { (column.means.as_deref().unwrap_or("Como la publica la fuente")) ". " (column.form()) }
                    }
                }
            }
            @if !table.closed.is_empty() { p { (closed(table)) } }
        }
    }
}

/// How much there is to ask, and up to when.
fn size(table: &Table) -> String {
    let rows = table.rows().map(|rows| fmt::count(i128::from(rows), "fila", "filas"));
    let until = table.local.manifest.source_updated_at.map(|at| time::date(at.local_date()));
    match (rows, until) {
        (Some(rows), Some(until)) => format!("Tiene {rows} y llega hasta el {until}."),
        (Some(rows), None) => format!("Tiene {rows}."),
        (None, Some(until)) => format!("Llega hasta el {until}."),
        (None, None) => String::new(),
    }
}

/// A name that writes itself in the question.
fn write(name: &str) -> Html {
    html! { button.write type="button" data-write=(name) { (name) } }
}

/// The columns that nobody may ask, by their reason.
fn closed(table: &Table) -> String {
    let mut told: Vec<(&str, Vec<&str>)> = Vec::new();
    for (name, why) in &table.closed {
        match told.iter_mut().find(|(known, _)| known == why) {
            Some((_, names)) => names.push(name),
            None => told.push((why, vec![name])),
        }
    }
    let sentence = |(why, names): (&str, Vec<&str>)| match names.as_slice() {
        [one] => format!("No se consulta {one} porque {why}."),
        many => format!("No se consultan {} columnas porque cada una {why}.", many.len()),
    };
    told.into_iter().map(sentence).collect::<Vec<_>>().join(" ")
}

pub(super) fn functions() -> Html {
    ui::more(
        "Funciones útiles",
        html! {
            ul.names {
                @for (name, says) in OURS {
                    li { (write(name)) span { (says) } }
                }
            }
        },
    )
}
