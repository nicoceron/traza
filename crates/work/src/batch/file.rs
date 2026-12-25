//! A file whose rows name cases that already exist. It never guesses which company a row means:
//! the page that takes pasted companies does that, in sight of whoever pastes them.

use std::collections::HashMap;

use serde::{Deserialize, Serialize};
use traza_kit::{Check, Error, Result, Rule, digest, rule};
use traza_reports::tabular::strict::{self, Bounds, Delimiter, Flaw};

pub const BOUNDS: Bounds = Bounds { bytes: 131_072, rows: 100, columns: 20, cell: 1000 };

/// Names of the column with the cases.
pub const NAMES: [&str; 6] = ["case_id", "case id", "id caso", "id de caso", "id del caso", "caso"];

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct File {
    pub csv_text: String,
    #[serde(default = "comma")]
    pub delimiter: Delimiter,
    #[serde(default = "yes")]
    pub has_header: bool,
    /// The column that somebody chose. Without it the file cannot start anything.
    #[serde(default)]
    pub case_id_column: Option<usize>,
}

fn comma() -> Delimiter {
    Delimiter::Comma
}

fn yes() -> bool {
    true
}

impl Check for File {
    fn check(&self) -> Result<(), Rule> {
        rule!(!self.csv_text.is_empty(), "BATCH_IMPORT_EMPTY", "csv_text");
        let column = self.case_id_column.unwrap_or_default();
        rule!(column < BOUNDS.columns, "BATCH_MAPPING_INVALID", "case_id_column");
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct Column {
    pub index: usize,
    pub header: String,
    pub samples: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct FileRow {
    pub row_id: String,
    pub case_id: String,
    pub error: Option<&'static str>,
    pub duplicate_of: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct FilePreview {
    pub input_sha256: String,
    pub file_bytes: usize,
    pub columns: Vec<Column>,
    pub case_id_column: Option<usize>,
    pub mapping_confirmed: bool,
    pub rows: Vec<FileRow>,
    pub blockers: Vec<&'static str>,
}

fn refused(flaw: Flaw) -> Error {
    match flaw {
        Flaw::TooHeavy | Flaw::TooManyRows => Error::invalid(
            "BATCH_IMPORT_TOO_LARGE",
            "Un lote puede tener hasta 100 filas y 128 KB. Divide el archivo.",
        ),
        Flaw::Hidden { line } => Error::invalid(
            "BATCH_ENCODING_INVALID",
            format!("La línea {line} tiene caracteres que no se pueden leer. Guarda el archivo como UTF-8."),
        )
        .with("line", line),
        Flaw::Quotes => Error::invalid(
            "BATCH_CSV_INVALID",
            "El archivo tiene comillas sin cerrar o mal puestas.",
        ),
        Flaw::Shape { row } => Error::invalid(
            "BATCH_IMPORT_SHAPE_INVALID",
            format!("La fila {row} tiene más de 20 columnas o una celda de más de 1.000 caracteres."),
        )
        .with("row", row),
        Flaw::Empty => Error::invalid("BATCH_IMPORT_EMPTY", "El archivo no tiene filas."),
    }
}

/// Whether a text can name a case.
pub fn case_id(text: &str) -> bool {
    let mut bytes = text.bytes();
    let first = bytes.next().is_some_and(|byte| byte.is_ascii_alphanumeric());
    let rest = |byte: u8| byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b':' | b'-');
    first && text.len() <= 160 && bytes.all(rest)
}

fn wrong(
    cells: &[String],
    width: usize,
    column: Option<usize>,
    case: &str,
) -> Option<&'static str> {
    if cells.len() != width {
        Some("BATCH_ROW_WIDTH_INVALID")
    } else if cells.iter().any(|cell| cell.trim_start().starts_with(['=', '+', '-', '@'])) {
        Some("BATCH_FORMULA_REJECTED")
    } else if cells.iter().any(|cell| cell.contains(['\t', '\r', '\n'])) {
        Some("BATCH_CELL_CONTROL_REJECTED")
    } else if column.is_none() {
        Some("BATCH_MAPPING_REQUIRED")
    } else {
        (!case_id(case)).then_some("BATCH_CASE_ID_INVALID")
    }
}

/// What each row of a file would do. Nothing is saved.
pub fn preview(file: &File) -> Result<FilePreview> {
    let (headers, rows) =
        strict::read(&file.csv_text, file.delimiter, file.has_header, &BOUNDS).map_err(refused)?;
    if file.case_id_column.is_some_and(|column| column >= headers.len()) {
        return Err(Error::invalid("BATCH_MAPPING_INVALID", "Elige una columna que exista."));
    }
    let column = file.case_id_column.or_else(|| {
        let known = |header: &String| NAMES.contains(&header.to_lowercase().as_str());
        let mut found = (0..headers.len()).filter(|at| file.has_header && known(&headers[*at]));
        let first = found.next();
        first.filter(|_| found.next().is_none())
    });
    let mut seen: HashMap<String, String> = HashMap::new();
    let mut out = Vec::with_capacity(rows.len());
    for (number, cells) in &rows {
        let case = column.and_then(|at| cells.get(at)).map(|cell| cell.trim()).unwrap_or_default();
        let error = wrong(cells, headers.len(), column, case);
        let row_id = number.to_string();
        let duplicate_of = if error.is_some() { None } else { seen.get(case).cloned() };
        if error.is_none() && duplicate_of.is_none() {
            seen.insert(case.to_owned(), row_id.clone());
        }
        out.push(FileRow { row_id, case_id: case.to_owned(), error, duplicate_of });
    }
    let blockers = [
        (file.case_id_column.is_none(), "BATCH_MAPPING_CONFIRMATION_REQUIRED"),
        (out.is_empty(), "BATCH_IMPORT_EMPTY"),
        (out.iter().any(|row| row.error.is_some()), "BATCH_IMPORT_INVALID_ROWS"),
    ];
    let columns = headers.into_iter().enumerate().map(|(index, header)| {
        let first = rows.iter().take(3);
        let samples = first.filter_map(|(_, cells)| cells.get(index).cloned()).collect();
        Column { index, header, samples }
    });
    Ok(FilePreview {
        input_sha256: digest(file),
        file_bytes: file.csv_text.len(),
        columns: columns.collect(),
        case_id_column: column,
        mapping_confirmed: file.case_id_column.is_some(),
        rows: out,
        blockers: blockers.iter().filter(|(applies, _)| *applies).map(|(_, code)| *code).collect(),
    })
}
