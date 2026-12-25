//! The columns of a file: what each one seems to hold, and its rows as text that keeps the row
//! numbers people see in their spreadsheet.

use traza_kit::{Error, Result};

use super::{
    intake::ImportOptions,
    model::{Field, MAX_CELL, MAX_COLUMNS, MAX_FILE, MAX_ROWS},
    text::hidden,
};
use crate::tabular::{Table, delimited, key};

/// Names of columns that say what they hold.
const HEADERS: [(Field, &[&str]); 7] = [
    (
        Field::Identifier,
        &[
            "nit",
            "identificacion",
            "numero de identificacion",
            "documento",
            "nit empresa",
            "nit o cedula",
            "numero de documento",
            "nro identificacion",
            "no identificacion",
            "nit con dv",
        ],
    ),
    (
        Field::PrimaryName,
        &[
            "nombre",
            "razon social",
            "nombre o razon social",
            "empresa",
            "name",
            "proveedor",
            "cliente",
            "tercero",
            "nombre tercero",
            "nombre del proveedor",
            "nombre del cliente",
        ],
    ),
    (Field::Alias, &["alias", "sigla", "otros nombres", "nombre comercial"]),
    (Field::Category, &["categoria", "motivo", "tipo", "clasificacion", "causal"]),
    (
        Field::PrivateNote,
        &[
            "nota",
            "notas",
            "nota privada",
            "observacion",
            "observaciones",
            "comentario",
            "comentarios",
        ],
    ),
    (Field::SourceReference, &["referencia", "fuente", "soporte", "referencia interna"]),
    (
        Field::ValidUntil,
        &["vigencia", "vigente hasta", "vence", "fecha de vencimiento", "valida hasta"],
    ),
];

fn field_of(header: &str) -> Option<Field> {
    let header = key(header);
    HEADERS.iter().find(|(_, names)| names.contains(&header.as_str())).map(|(field, _)| *field)
}

/// A suggestion. What is imported always carries the choice of the person.
pub fn propose(headers: &[String]) -> Vec<Field> {
    let mut proposed = Vec::with_capacity(headers.len());
    for header in headers {
        let field = field_of(header).unwrap_or(Field::Ignore);
        let taken = field != Field::Alias && proposed.contains(&field);
        proposed.push(if taken { Field::Ignore } else { field });
    }
    proposed
}

/// A spreadsheet as delimited text that keeps the number of every row, ready to be previewed.
pub struct Prepared {
    pub text: String,
    /// Row with the names of the columns, or the first one when they have none.
    pub first_row: usize,
    pub has_header: bool,
    pub notes: Vec<String>,
}

/// Titles above the column names become blank lines.
pub fn prepare(table: &Table) -> Result<Prepared> {
    let header = table.header(|name| field_of(name).is_some());
    let rows = &table.rows[header..];
    let first = rows.first();
    // Without names people start right away with the first company.
    let has_header = first.is_none_or(|row| {
        row.cells.iter().any(|cell| field_of(cell).is_some())
            || !row.cells.iter().any(|cell| traza_kit::nit::parse(cell).is_some())
    });
    let mut notes = table.notes.clone();
    let width = first.map_or(0, |row| row.cells.len());
    let known = |at: usize| first.is_some_and(|row| field_of(&row.cells[at]).is_some());
    let filled = |at: usize| rows.iter().any(|row| !row.cells[at].is_empty());
    let mut columns: Vec<_> = (0..width).filter(|at| filled(*at)).collect();
    if columns.len() > MAX_COLUMNS {
        notes.push(format!(
            "El archivo tiene {} columnas. Se muestran {MAX_COLUMNS}, primero las que se reconocen.",
            columns.len()
        ));
        columns.sort_by_key(|at| (!known(*at), *at));
        columns.truncate(MAX_COLUMNS);
        columns.sort_unstable();
    }
    if rows.len() > MAX_ROWS + 1 {
        return Err(too_large("El archivo tiene más de 5.000 filas. Divídelo en varios."));
    }
    let mut text = String::new();
    let (mut line, mut cut) = (1, 0);
    for row in rows {
        while line < row.number {
            text.push('\n');
            line += 1;
        }
        for (position, at) in columns.iter().enumerate() {
            if position > 0 {
                text.push(',');
            }
            let mut cell = row.cells[*at].as_str();
            if let Some((end, _)) = cell.char_indices().nth(MAX_CELL) {
                cell = &cell[..end];
                cut += 1;
            }
            quote(&mut text, cell);
        }
        text.push('\n');
        line += 1;
    }
    if cut > 0 {
        notes.push("Los textos de más de 1.000 caracteres se recortaron.".into());
    }
    if text.len() > MAX_FILE {
        return Err(too_large(
            "El archivo trae más texto del que cabe en una importación. Divídelo o quita columnas.",
        ));
    }
    let first_row = first.map_or(1, |row| row.number);
    Ok(Prepared { text, first_row, has_header, notes })
}

fn quote(out: &mut String, cell: &str) {
    if cell.contains([',', '"', '\n', '\r']) {
        out.push('"');
        out.push_str(&cell.replace('"', "\"\""));
        out.push('"');
    } else {
        out.push_str(cell);
    }
}

fn too_large(message: &'static str) -> Error {
    Error::invalid("PRIVATE_LIST_IMPORT_TOO_LARGE", message)
}

/// The names of the columns and the rows with something written, by their number.
pub type Parsed = (Vec<String>, Vec<(usize, Vec<String>)>);

/// Reads delimited text without guessing: anything odd refuses the whole file.
pub fn parse(options: &ImportOptions) -> Result<Parsed> {
    let text = options.csv_text.strip_prefix('\u{feff}').unwrap_or(&options.csv_text);
    if options.csv_text.len() > MAX_FILE {
        return Err(too_large(
            "El archivo trae más texto del que cabe en una importación. Deja solo las columnas que necesitas o divídelo en varios.",
        ));
    }
    if let Some(at) = text.find(hidden) {
        let line = text[..at].matches('\n').count() + 1;
        return Err(Error::invalid(
            "PRIVATE_LIST_ENCODING_INVALID",
            format!("La línea {line} tiene caracteres que no se pueden leer. Guarda el archivo como UTF-8."),
        )
        .with("line", line));
    }
    let records = delimited::records(text, options.delimiter.char(), true).map_err(|_| {
        Error::invalid(
            "PRIVATE_LIST_CSV_INVALID",
            "El archivo tiene comillas sin cerrar o mal puestas.",
        )
    })?;
    let mut rows = Vec::new();
    for (at, cells) in records.into_iter().enumerate() {
        if cells.iter().all(|cell| cell.trim().is_empty()) {
            continue;
        }
        let row = at + 1;
        if cells.len() > MAX_COLUMNS || cells.iter().any(|c| c.chars().count() > MAX_CELL) {
            return Err(Error::invalid(
                "PRIVATE_LIST_IMPORT_SHAPE_INVALID",
                format!(
                    "La fila {row} tiene más de 20 columnas o una celda de más de 1.000 caracteres."
                ),
            )
            .with("row", row));
        }
        rows.push((row, cells));
        if rows.len() > MAX_ROWS + usize::from(options.has_header) {
            return Err(too_large("El archivo tiene más de 5.000 filas. Divídelo en varios."));
        }
    }
    let Some((_, first)) = rows.first() else {
        return Err(Error::invalid("PRIVATE_LIST_IMPORT_EMPTY", "El archivo no tiene filas."));
    };
    let headers = if options.has_header {
        let tidy = |cell: &String| cell.split_whitespace().collect::<Vec<_>>().join(" ");
        let headers = first.iter().map(|cell| tidy(cell).chars().take(120).collect()).collect();
        rows.remove(0);
        headers
    } else {
        (1..=first.len()).map(|at| format!("Columna {at}")).collect()
    };
    Ok((headers, rows))
}
