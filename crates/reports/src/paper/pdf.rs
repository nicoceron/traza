//! The document on paper. The template, the fonts and the content travel inside the
//! application: setting a report reads nothing from the disk or the network.

use std::sync::LazyLock;

use chrono::{Datelike, Timelike};
use serde::Serialize;
use serde_json::{Value, json};
use traza_kit::{At, Error, Result};
use typst::{
    Library, LibraryExt, World, comemo,
    diag::{FileError, FileResult, SourceDiagnostic},
    foundations::{Bytes, Datetime, Duration, Smart},
    syntax::{FileId, RootedPath, Source, VirtualPath, VirtualRoot},
    text::{Font, FontBook},
    utils::LazyHash,
};
use typst_layout::PagedDocument;
use typst_pdf::{PdfOptions, Timestamp};

use super::{
    Paper,
    blocks::{self, Block, Table},
};

pub const TEMPLATE: &str = include_str!("../../assets/informe.typ");

/// Archivo is the voice of the product. DejaVu Sans Mono sets digests, and lends the letters
/// that Archivo does not have.
static FONTS: LazyLock<Vec<Font>> = LazyLock::new(|| {
    let files: [&'static [u8]; 2] = [
        include_bytes!("../../assets/archivo.ttf"),
        include_bytes!("../../assets/dejavu-sans-mono.ttf"),
    ];
    files.into_iter().filter_map(|file| Font::new(Bytes::new(file), 0)).collect()
});
static BOOK: LazyLock<LazyHash<FontBook>> =
    LazyLock::new(|| LazyHash::new(FontBook::from_fonts(&*FONTS)));
static LIBRARY: LazyLock<LazyHash<Library>> = LazyLock::new(|| LazyHash::new(Library::default()));

/// Compiled pieces that are kept for the next report.
const WARM: usize = 4;

#[derive(Serialize)]
struct Sheet<'a> {
    issuer: &'a str,
    kind: &'a str,
    edition: &'a str,
    title: &'a str,
    /// The title as readers list it. Their own letters draw it, so it stays as it was written.
    document: &'a str,
    parts: Vec<Part>,
    annex: Vec<Annex>,
    /// How to check the report. It closes the document, after the annex.
    last: Option<Part>,
}

/// The numbers behind a chart.
#[derive(Serialize)]
struct Annex {
    number: usize,
    title: String,
    table: Table,
}

#[derive(Serialize)]
struct Part {
    name: &'static str,
    blocks: Vec<Block>,
}

/// Everything typst can see: the template and the content of one report.
struct Desk {
    template: Source,
    content: (FileId, Bytes),
}

impl World for Desk {
    fn library(&self) -> &LazyHash<Library> {
        &LIBRARY
    }

    fn book(&self) -> &LazyHash<FontBook> {
        &BOOK
    }

    fn main(&self) -> FileId {
        self.template.id()
    }

    fn source(&self, id: FileId) -> FileResult<Source> {
        if id == self.template.id() {
            Ok(self.template.clone())
        } else {
            Err(FileError::AccessDenied)
        }
    }

    fn file(&self, id: FileId) -> FileResult<Bytes> {
        if id == self.content.0 { Ok(self.content.1.clone()) } else { Err(FileError::AccessDenied) }
    }

    fn font(&self, index: usize) -> Option<Font> {
        FONTS.get(index).cloned()
    }

    fn today(&self, _: Option<Duration>) -> Option<Datetime> {
        None
    }
}

fn place(name: &str) -> Result<FileId> {
    let path = VirtualPath::new(name).map_err(|cause| Error::internal(format!("{cause:?}")))?;
    Ok(RootedPath::new(VirtualRoot::Project, path).intern())
}

/// Takes the numbers of every chart out of the reading, wherever the chart is.
fn apart(blocks: &mut [Block], annex: &mut Vec<Annex>) {
    for block in blocks {
        match block {
            Block::Chart(chart) => {
                let Some(table) = chart.data.take() else { continue };
                let number = annex.len();
                chart.annex = Some(number);
                annex.push(Annex { number, title: chart.title.clone(), table });
            }
            Block::Note { blocks, .. } | Block::Quote { blocks } => apart(blocks, annex),
            Block::List { items, .. } => items.iter_mut().for_each(|item| apart(item, annex)),
            _ => {}
        }
    }
}

/// Stands for a letter that neither font has.
const UNKNOWN: char = '□';
const MISSING: &str = "El signo □ ocupa el lugar de letras o símbolos que este PDF no puede dibujar. La página web del informe sí los muestra.";

fn drawn(letter: char) -> bool {
    letter.is_whitespace()
        || FONTS.iter().any(|font| font.info().coverage.contains(u32::from(letter)))
}

/// Joiners, marks of direction and the shades of an emoji. On their own they draw nothing.
fn silent(letter: char) -> bool {
    matches!(letter, '\u{ad}' | '\u{200b}'..='\u{200f}' | '\u{2060}' | '\u{feff}')
        || matches!(letter, '\u{fe00}'..='\u{fe0f}' | '\u{1f3fb}'..='\u{1f3ff}')
}

/// Puts a sign where a letter cannot be drawn, so that nothing goes missing without a trace.
fn legible(value: &mut Value, missing: &mut bool) {
    match value {
        Value::String(text) if text.chars().all(|letter| drawn(letter) && !silent(letter)) => {}
        Value::String(text) => {
            let letters = text.chars().filter(|letter| !silent(*letter));
            let seen = letters.map(|letter| if drawn(letter) { letter } else { UNKNOWN });
            *text = seen.collect();
            *missing |= text.contains(UNKNOWN);
        }
        Value::Array(items) => items.iter_mut().for_each(|item| legible(item, missing)),
        Value::Object(fields) => {
            for (name, item) in fields {
                if name != "link" && name != "document" {
                    legible(item, missing);
                }
            }
        }
        _ => {}
    }
}

/// Sets the document. The same report always gives the same bytes: nothing in the file comes
/// from the moment or the machine that made it.
pub fn set(paper: &Paper, report: &str, at: At) -> Result<Vec<u8>> {
    let mut annex = Vec::new();
    let parts = paper.parts.iter().map(|part| {
        let mut blocks = blocks::read(&part.body.clone().into_string());
        apart(&mut blocks, &mut annex);
        Part { name: part.name, blocks }
    });
    let mut parts: Vec<Part> = parts.collect();
    let last = parts.pop();
    let sheet = Sheet {
        issuer: &paper.issuer,
        kind: paper.kind,
        edition: &paper.edition,
        title: &paper.title,
        document: &paper.title,
        parts,
        annex,
        last,
    };
    let (mut sheet, mut missing) = (serde_json::to_value(&sheet)?, false);
    legible(&mut sheet, &mut missing);
    if missing {
        // The part before the last one explains how to read the document.
        let reading = sheet["parts"].as_array_mut().and_then(|parts| parts.last_mut());
        if let Some(blocks) = reading.and_then(|part| part["blocks"].as_array_mut()) {
            blocks.push(json!({"kind": "text", "look": "body", "spans": [{"text": MISSING}]}));
        }
    }
    let desk = Desk {
        template: Source::new(place("informe.typ")?, TEMPLATE.into()),
        content: (place("informe.json")?, Bytes::new(serde_json::to_vec(&sheet)?)),
    };
    let document = typst::compile::<PagedDocument>(&desk).output.map_err(|all| failed(&all))?;
    let options = PdfOptions {
        ident: Smart::Custom(report.into()),
        creator: Smart::Custom(Some("Traza".into())),
        timestamp: moment(at),
        ..PdfOptions::default()
    };
    let file = typst_pdf::pdf(&document, &options).map_err(|all| failed(&all))?;
    comemo::evict(WARM);
    Ok(file)
}

fn moment(at: At) -> Option<Timestamp> {
    let local = at.local();
    let part = |value: u32| u8::try_from(value).ok();
    let time = Datetime::from_ymd_hms(
        local.year(),
        part(local.month())?,
        part(local.day())?,
        part(local.hour())?,
        part(local.minute())?,
        part(local.second())?,
    )?;
    // Colombia is five hours behind UTC the whole year.
    Timestamp::new_local(time, -5 * 60)
}

/// The template never quotes the content in its errors, so they are safe to log.
fn failed(all: &[SourceDiagnostic]) -> Error {
    let messages: Vec<&str> = all.iter().map(|one| one.message.as_str()).collect();
    Error::internal(format!("report could not be set: {}", messages.join("; ")))
}
