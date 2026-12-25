//! Words of a Word file. Runs only inside the reading process.

use quick_xml::{Reader, events::Event};

use super::{BREAK, MAX_GAP, plain};
use crate::archive::{Archive, of_word};

const MAX_XML: u64 = 100 * 1024 * 1024;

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

/// A cell of a table, with the columns it takes.
struct Cell {
    text: String,
    columns: usize,
}

/// What is being read: the page, and over it every table that is still open.
#[derive(Default)]
struct Flow {
    page: String,
    rows: Vec<Vec<Cell>>,
}

impl Flow {
    /// Where the next words go. Those between two cells go to the one before.
    fn text(&mut self) -> &mut String {
        let open = self.rows.iter_mut().rev().find_map(|row| row.last_mut());
        open.map_or(&mut self.page, |cell| &mut cell.text)
    }

    fn close_row(&mut self) {
        let Some(cells) = self.rows.pop() else { return };
        let text = row(&cells);
        self.text().push_str(&text);
    }
}

/// A row in one line, with a tab after each column, so that every value stays under its heading.
fn row(cells: &[Cell]) -> String {
    // A table with one cell is a frame around whole paragraphs.
    if let [frame] = cells {
        return format!("{}\n", frame.text.trim_end_matches('\n'));
    }
    let mut text = String::new();
    for cell in cells {
        text.push_str(&plain(&cell.text));
        text.extend(std::iter::repeat_n('\t', cell.columns.min(MAX_GAP)));
    }
    text.truncate(text.trim_end_matches('\t').len());
    text.push('\n');
    // A page that ends in the middle of a row ends after it.
    if cells.iter().any(|cell| cell.text.contains(BREAK)) {
        text.push(BREAK);
    }
    text
}

fn flow(xml: &str) -> Option<String> {
    let mut reader = Reader::from_str(xml);
    let mut flow = Flow::default();
    let mut words = false;
    loop {
        match reader.read_event().ok()? {
            Event::Start(tag) => match tag.local_name().as_ref() {
                "t" => words = true,
                "tr" => flow.rows.push(Vec::new()),
                "tc" => {
                    let cell = Cell { text: String::new(), columns: 1 };
                    if let Some(row) = flow.rows.last_mut() {
                        row.push(cell);
                    }
                }
                // Settings, older copies of the same drawing and text that was moved away.
                "pPr" | "rPr" | "tblPr" | "trPr" | "tcPrChange" | "sectPr" | "Fallback"
                | "moveFrom" => {
                    reader.read_to_end(tag.to_end().name()).ok()?;
                }
                _ => {}
            },
            Event::Empty(tag) => match tag.local_name().as_ref() {
                "tab" | "ptab" => flow.text().push('\t'),
                "cr" => flow.text().push('\n'),
                "br" => {
                    let kind = tag.try_get_attribute("w:type").ok()?;
                    let page = kind.is_some_and(|kind| kind.value.as_ref() == "page");
                    flow.text().push(if page { BREAK } else { '\n' });
                }
                "lastRenderedPageBreak" => flow.text().push(BREAK),
                "noBreakHyphen" => flow.text().push('-'),
                "gridSpan" => {
                    let columns = tag.try_get_attribute("w:val").ok()?;
                    let columns = columns.and_then(|value| value.value.as_ref().parse().ok());
                    let cell = flow.rows.last_mut().and_then(|row| row.last_mut());
                    if let (Some(cell), Some(columns)) = (cell, columns) {
                        cell.columns = columns;
                    }
                }
                _ => {}
            },
            Event::Text(part) if words => flow.text().push_str(&part.xml10_content()),
            Event::CData(part) if words => flow.text().push_str(&part.xml10_content()),
            Event::GeneralRef(name) if words => match name.resolve_char_ref().ok()? {
                Some(letter) => flow.text().push(letter),
                None => flow.text().push_str(quick_xml::escape::resolve_xml_entity(&name)?),
            },
            Event::End(tag) => match tag.local_name().as_ref() {
                "t" => words = false,
                "p" => flow.text().push('\n'),
                "tr" => flow.close_row(),
                _ => {}
            },
            Event::Eof => return Some(flow.page),
            _ => {}
        }
    }
}
