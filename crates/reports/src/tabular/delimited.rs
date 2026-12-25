//! Delimited text: CSV and its relatives, in the encodings people really save them in.

use encoding_rs::{Encoding, UTF_8, WINDOWS_1252};
use traza_kit::{Error, Result};

use super::{Collector, Table};

/// A quoted field that never ends, or text after its closing quote.
pub struct Unbalanced;

/// Splits text into records. A blank line comes out as an empty record, so the position of a
/// record is the row number a spreadsheet shows.
///
/// `strict` refuses misplaced quotes. Otherwise they are taken as part of the text.
pub fn records(text: &str, delimiter: char, strict: bool) -> Result<Vec<Vec<String>>, Unbalanced> {
    #[derive(PartialEq)]
    enum At {
        Start,
        Plain,
        Quoted,
        Closed,
    }
    let mut records = Vec::new();
    let mut record: Vec<String> = Vec::new();
    let mut field = String::new();
    let mut at = At::Start;
    let mut chars = text.chars().peekable();
    while let Some(c) = chars.next() {
        match c {
            '"' if at == At::Start => at = At::Quoted,
            '"' if at == At::Quoted => at = At::Closed,
            '"' if at == At::Closed => {
                field.push('"');
                at = At::Quoted;
            }
            c if at == At::Quoted => field.push(c),
            '\r' | '\n' => {
                if c == '\r' && chars.peek() == Some(&'\n') {
                    chars.next();
                }
                if !(record.is_empty() && at == At::Start) {
                    record.push(std::mem::take(&mut field));
                }
                records.push(std::mem::take(&mut record));
                at = At::Start;
            }
            c if c == delimiter => {
                record.push(std::mem::take(&mut field));
                at = At::Start;
            }
            c => {
                if at == At::Closed && strict {
                    return Err(Unbalanced);
                }
                field.push(c);
                at = At::Plain;
            }
        }
    }
    if at == At::Quoted {
        return Err(Unbalanced);
    }
    if !(record.is_empty() && at == At::Start) {
        record.push(field);
        records.push(record);
    }
    Ok(records)
}

/// Reads a file whose encoding and delimiter are not declared anywhere.
pub fn table(bytes: &[u8]) -> Result<Table> {
    let text = decode(bytes)?;
    let (delimiter, body) = declared(&text).unwrap_or_else(|| (guess(&text), text.clone()));
    let records = split(&body, delimiter);
    let mut rows = Collector::new();
    for (at, record) in records.iter().enumerate() {
        for (column, cell) in record.iter().enumerate() {
            rows.cell(at + 1, column, cell)?;
        }
    }
    let mut table = Table::default();
    table.rows = rows.finish(&mut table.notes);
    Ok(table)
}

/// Excel in Spanish saves CSV in Windows-1252; other programs use UTF-8 or UTF-16.
fn decode(bytes: &[u8]) -> Result<String> {
    if let Some((encoding, mark)) = Encoding::for_bom(bytes) {
        return Ok(encoding.decode_without_bom_handling(&bytes[mark..]).0.into_owned());
    }
    // Text never has zeros. Files with them are images, documents or compressed files.
    if bytes.contains(&0) {
        return Err(Error::invalid(
            "SPREADSHEET_KIND",
            "Sube un archivo de Excel (.xlsx o .xls) o un CSV.",
        ));
    }
    let encoding = if std::str::from_utf8(bytes).is_ok() { UTF_8 } else { WINDOWS_1252 };
    Ok(encoding.decode_without_bom_handling(bytes).0.into_owned())
}

/// Excel accepts a first line such as `sep=;`. It stays as a blank line to keep the numbers.
fn declared(text: &str) -> Option<(char, String)> {
    let line = text.lines().next()?;
    let delimiter = line.trim_matches('"').strip_prefix("sep=")?.chars().next()?;
    Some((delimiter, text[line.len()..].to_owned()))
}

/// The delimiter that splits the most rows into the same number of columns.
fn guess(text: &str) -> char {
    let score = |delimiter: char| {
        let sample: String = text.lines().take(60).flat_map(|line| [line, "\n"]).collect();
        let mut widths: Vec<usize> = split(&sample, delimiter)
            .iter()
            .filter(|record| record.iter().any(|cell| !cell.trim().is_empty()))
            .map(Vec::len)
            .collect();
        widths.sort_unstable();
        let common = widths.chunk_by(|a, b| a == b).max_by_key(|run| run.len() * (run[0] - 1));
        common.map_or(0, |run| run.len() * (run[0] - 1))
    };
    // On a tie the first one wins: Excel in Spanish writes semicolons.
    [';', '\t', ',', '|'].into_iter().rev().max_by_key(|d| score(*d)).unwrap_or(';')
}

/// A quote that never closes would swallow the rest of the file: then quotes are plain text.
fn split(text: &str, delimiter: char) -> Vec<Vec<String>> {
    records(text, delimiter, false).unwrap_or_else(|_| {
        text.lines().map(|line| line.split(delimiter).map(str::to_owned).collect()).collect()
    })
}
