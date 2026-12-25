//! Delimited text that comes from another program or goes to one. Reading guesses nothing:
//! anything odd refuses the whole file. Writing leaves nothing that a spreadsheet would run.

use traza_kit::choice;

use super::delimited;

choice! {
    /// What separates the cells.
    pub enum Delimiter { Comma = "," => "Coma", Semicolon = ";" => "Punto y coma", Tab = "\t" => "Tabulación" }
}

impl Delimiter {
    pub fn char(self) -> char {
        match self {
            Self::Comma => ',',
            Self::Semicolon => ';',
            Self::Tab => '\t',
        }
    }
}

/// How large a file may be.
#[derive(Debug, Clone, Copy)]
pub struct Bounds {
    pub bytes: usize,
    /// Rows below the names of the columns.
    pub rows: usize,
    pub columns: usize,
    /// Characters of one cell.
    pub cell: usize,
}

/// Why a file was refused. Lines and rows count from one, as a spreadsheet shows them.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Flaw {
    TooHeavy,
    TooManyRows,
    /// Characters that cannot be read or that nobody would see.
    Hidden {
        line: usize,
    },
    /// Quotes that are not closed or are out of place.
    Quotes,
    /// Too many columns, or too much text in a cell.
    Shape {
        row: usize,
    },
    Empty,
}

/// The names of the columns and the rows with something written, by their number.
pub type Parsed = (Vec<String>, Vec<(usize, Vec<String>)>);

/// Characters with no shape of their own, which a person would not notice in a name.
pub fn hidden(c: char) -> bool {
    matches!(c,
        '\0'..='\u{8}' | '\u{b}' | '\u{c}' | '\u{e}'..='\u{1f}' | '\u{7f}'..='\u{9f}'
        | '\u{200b}'..='\u{200f}' | '\u{2028}'..='\u{202e}' | '\u{2060}'..='\u{2069}'
        | '\u{feff}' | '\u{fffd}')
}

pub fn read(
    text: &str,
    delimiter: Delimiter,
    has_header: bool,
    bounds: &Bounds,
) -> Result<Parsed, Flaw> {
    if text.len() > bounds.bytes {
        return Err(Flaw::TooHeavy);
    }
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    if let Some(at) = text.find(hidden) {
        return Err(Flaw::Hidden { line: text[..at].matches('\n').count() + 1 });
    }
    let records = delimited::records(text, delimiter.char(), true).map_err(|_| Flaw::Quotes)?;
    let mut rows = Vec::new();
    for (at, cells) in records.into_iter().enumerate() {
        if cells.iter().all(|cell| cell.trim().is_empty()) {
            continue;
        }
        let row = at + 1;
        let long = |cell: &String| cell.chars().count() > bounds.cell;
        if cells.len() > bounds.columns || cells.iter().any(long) {
            return Err(Flaw::Shape { row });
        }
        rows.push((row, cells));
        if rows.len() > bounds.rows + usize::from(has_header) {
            return Err(Flaw::TooManyRows);
        }
    }
    let Some((_, first)) = rows.first() else { return Err(Flaw::Empty) };
    let headers = if has_header {
        let tidy = |cell: &String| cell.split_whitespace().collect::<Vec<_>>().join(" ");
        let headers = first.iter().map(|cell| tidy(cell).chars().take(120).collect()).collect();
        rows.remove(0);
        headers
    } else {
        (1..=first.len()).map(|at| format!("Columna {at}")).collect()
    };
    Ok((headers, rows))
}

/// Starts of a cell that a spreadsheet would run as a formula.
pub const FORMULA: [char; 7] = ['=', '+', '-', '@', '\t', '\r', '\n'];

/// Rows as delimited text, with how many cells had to be made harmless. Every cell goes between
/// quotes, and one that a spreadsheet would run gets a leading apostrophe that turns it into
/// text.
pub fn csv<R: AsRef<[String]>>(rows: impl IntoIterator<Item = R>) -> (String, i64) {
    let mut out = String::new();
    let mut neutralized = 0;
    for row in rows {
        for (at, cell) in row.as_ref().iter().enumerate() {
            if at > 0 {
                out.push(',');
            }
            out.push('"');
            if cell.starts_with(FORMULA) {
                out.push('\'');
                neutralized += 1;
            }
            out.push_str(&cell.replace('"', "\"\""));
            out.push('"');
        }
        out.push_str("\r\n");
    }
    (out, neutralized)
}
