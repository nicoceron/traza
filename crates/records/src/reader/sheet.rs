//! Rows of Excel and CSV files, with a tab between cells. Runs only inside the reading process.

use std::io::Cursor;

use calamine::{DataRef, Reader as _, Xlsx};

use super::{BREAK, MAX_GAP, plain};

/// Every sheet of a workbook: its name, then its rows with cells separated by tabs. An empty
/// cell keeps its tab, so that what follows stays under its own heading.
pub(super) fn excel(bytes: &[u8]) -> Option<String> {
    let mut book = Xlsx::new(Cursor::new(bytes)).ok()?;
    let mut text = String::new();
    for sheet in book.sheet_names() {
        // A sheet that holds only a chart has no cells to read.
        let Ok(mut cells) = book.worksheet_cells_reader(&sheet) else { continue };
        if !text.is_empty() {
            text.push(BREAK);
        }
        text.push_str(&sheet);
        text.push('\n');
        let first = cells.dimensions().start.1;
        let mut last = None;
        while let Some(cell) = cells.next_cell().ok()? {
            let value = shown(cell.get_value());
            if value.is_empty() {
                continue;
            }
            let (row, column) = cell.get_position();
            let from = match last {
                Some((above, before)) if above == row => before,
                Some((above, _)) => {
                    // Rows left blank separate one table from the next.
                    text.push_str(if row > above + 1 { "\n\n" } else { "\n" });
                    first
                }
                None => first,
            };
            let skipped = (column.saturating_sub(from) as usize).min(MAX_GAP);
            text.extend(std::iter::repeat_n('\t', skipped));
            text.push_str(&plain(&value));
            last = Some((row, column));
        }
        text.push('\n');
    }
    Some(text)
}

/// The rows of a CSV file with cells separated by tabs, and without the quotes around some.
pub(super) fn csv(text: &str) -> String {
    let text = text.replace("\r\n", "\n").replace('\r', "\n");
    let Some(sign) = separator(&text) else { return text };
    let mut rows = String::with_capacity(text.len());
    let mut letters = text.chars().peekable();
    let (mut begins, mut quoted) = (true, false);
    while let Some(letter) = letters.next() {
        let ends = !quoted && (letter == sign || letter == '\n');
        match letter {
            _ if ends => rows.push(if letter == sign { '\t' } else { '\n' }),
            '"' if quoted && letters.peek() == Some(&'"') => rows.extend(letters.next()),
            '"' if quoted => quoted = false,
            // Elsewhere it is part of the words, as in 2" for two inches.
            '"' if begins => quoted = true,
            '\n' | '\t' => rows.push(' '),
            letter => rows.push(letter),
        }
        begins = ends;
    }
    // Quotes that never close do not say where a cell ends.
    if quoted { text } else { rows }
}

/// The sign between the cells: the one most lines have. Commas may be decimals, so any other wins
/// a tie.
fn separator(text: &str) -> Option<char> {
    let lines: Vec<_> = text.lines().filter(|line| !line.trim().is_empty()).take(50).collect();
    let uses = |sign: char| lines.iter().filter(|line| line.contains(sign)).count();
    [',', '|', '\t', ';'].into_iter().filter(|sign| uses(*sign) > 0).max_by_key(|sign| uses(*sign))
}

fn shown(value: &DataRef<'_>) -> String {
    match value {
        DataRef::Int(number) => number.to_string(),
        DataRef::Float(number) => amount(*number),
        DataRef::String(text) | DataRef::DateTimeIso(text) | DataRef::DurationIso(text) => {
            text.clone()
        }
        DataRef::SharedString(text) => (*text).to_owned(),
        DataRef::Bool(value) => if *value { "VERDADERO" } else { "FALSO" }.into(),
        // Below one day there is no date, only an hour.
        DataRef::DateTime(moment) if moment.is_duration() || moment.as_f64() < 1.0 => {
            let minutes = (moment.as_f64() * 24.0 * 60.0).round() as i64;
            format!("{}:{:02}", minutes / 60, (minutes % 60).abs())
        }
        DataRef::DateTime(moment) => {
            let (year, month, day, hour, minute, _, _) = moment.to_ymd_hms_milli();
            if (hour, minute) == (0, 0) {
                format!("{year}-{month:02}-{day:02}")
            } else {
                format!("{year}-{month:02}-{day:02} {hour:02}:{minute:02}")
            }
        }
        DataRef::Error(error) => error.to_string(),
        DataRef::Empty => String::new(),
    }
}

/// A number as Excel shows it here: 15 digits at most and a decimal comma.
fn amount(number: f64) -> String {
    let rounded: f64 = format!("{number:.14e}").parse().unwrap_or(number);
    rounded.to_string().replace('.', ",")
}
