//! Words of Word and Excel files. Runs only inside the reading process.

use std::io::Cursor;

use calamine::{DataRef, Reader as _, Xlsx};
use quick_xml::{Reader, events::Event};

use crate::archive::{Archive, of_word};

const MAX_XML: u64 = 100 * 1024 * 1024;
/// Marks the end of a page.
const BREAK: char = '\u{c}';

/// The text of a Word file in reading order: what repeats on top, the body and its notes.
pub(super) fn word(bytes: &[u8]) -> Option<String> {
    let archive = Archive::open(bytes).ok()?;
    let mut text = String::new();
    let mut seen = Vec::new();
    for part in ["header", "document", "footnotes", "endnotes", "footer"] {
        let mut names: Vec<_> = archive.names().filter(|name| of_word(name, part)).collect();
        names.sort_unstable();
        for name in names {
            let xml = String::from_utf8(archive.read(name, MAX_XML)?).ok()?;
            let flow = flow(&xml)?;
            // The same heading is stored once for each kind of page.
            if !flow.trim().is_empty() && !seen.contains(&flow) {
                text.push_str(&flow);
                seen.push(flow);
            }
        }
    }
    Some(text)
}

fn flow(xml: &str) -> Option<String> {
    let mut reader = Reader::from_str(xml);
    let mut text = String::new();
    let mut words = false;
    loop {
        match reader.read_event().ok()? {
            Event::Start(tag) => match tag.local_name().as_ref() {
                "t" => words = true,
                // Settings, older copies of the same drawing and text that was moved away.
                "pPr" | "rPr" | "tblPr" | "trPr" | "tcPr" | "sectPr" | "Fallback" | "moveFrom" => {
                    reader.read_to_end(tag.to_end().name()).ok()?;
                }
                _ => {}
            },
            Event::Empty(tag) => match tag.local_name().as_ref() {
                "tab" | "ptab" => text.push('\t'),
                "cr" => text.push('\n'),
                "br" => {
                    let kind = tag.try_get_attribute("w:type").ok()?;
                    let page = kind.is_some_and(|kind| kind.value.as_ref() == "page");
                    text.push(if page { BREAK } else { '\n' });
                }
                "lastRenderedPageBreak" => text.push(BREAK),
                "noBreakHyphen" => text.push('-'),
                _ => {}
            },
            Event::Text(part) if words => text.push_str(&part.xml10_content()),
            Event::CData(part) if words => text.push_str(&part.xml10_content()),
            Event::GeneralRef(name) if words => match name.resolve_char_ref().ok()? {
                Some(letter) => text.push(letter),
                None => text.push_str(quick_xml::escape::resolve_xml_entity(&name)?),
            },
            Event::End(tag) => match tag.local_name().as_ref() {
                "t" => words = false,
                "p" => text.push('\n'),
                "tc" => close(&mut text, '\t'),
                "tr" => close(&mut text, '\n'),
                _ => {}
            },
            Event::Eof => return Some(text),
            _ => {}
        }
    }
}

/// Ends a cell or a row in place of the line its last paragraph left.
fn close(text: &mut String, with: char) {
    while text.ends_with(['\n', '\t']) && text.len() > 1 {
        text.pop();
    }
    text.push(with);
}

/// Every sheet of a workbook: its name, then its rows with cells separated by tabs.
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
        let mut row = None;
        while let Some(cell) = cells.next_cell().ok()? {
            let value = shown(cell.get_value());
            if value.is_empty() {
                continue;
            }
            let here = cell.get_position().0;
            match row {
                Some(last) if last == here => text.push('\t'),
                Some(_) => text.push('\n'),
                None => {}
            }
            row = Some(here);
            text.push_str(&value.replace(['\n', '\r', '\t'], " "));
        }
        text.push('\n');
    }
    Some(text)
}

fn shown(value: &DataRef<'_>) -> String {
    match value {
        DataRef::Int(number) => number.to_string(),
        DataRef::Float(number) => number.to_string(),
        DataRef::String(text) | DataRef::DateTimeIso(text) | DataRef::DurationIso(text) => {
            text.clone()
        }
        DataRef::SharedString(text) => (*text).to_owned(),
        DataRef::Bool(value) => if *value { "VERDADERO" } else { "FALSO" }.into(),
        DataRef::DateTime(moment) if moment.is_duration() => moment.as_f64().to_string(),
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
