//! An Excel file where every cell is text, or a number or a day when somebody will add it up or
//! put it in order. Nothing in it can run as a formula, and what people type in it, such as a NIT
//! or a date, stays as they typed it.

use std::{
    borrow::Cow,
    io::{Cursor, Write as _},
};

use chrono::NaiveDate;
use traza_kit::{Error, Result};
use zip::{ZipWriter, write::SimpleFileOptions};

const TYPES: &str = r#"<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>"#;
const ROOT: &str = r#"<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>"#;
const LINKS: &str = r#"<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="looks" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>"#;

/// What one cell holds.
#[derive(Clone)]
pub enum Cell {
    Text(String),
    /// Written with a point before its decimals and nothing between its thousands.
    Number(String),
    Day(NaiveDate),
}

impl Cell {
    /// Empty when there is nothing to say.
    pub fn text(value: Option<impl ToString>) -> Self {
        Self::Text(value.map(|value| value.to_string()).unwrap_or_default())
    }

    /// Empty when nobody knows it, which is not the same as a zero.
    pub fn number(value: Option<impl ToString>) -> Self {
        value.map_or_else(|| Self::Text(String::new()), |value| Self::Number(value.to_string()))
    }

    pub fn day(value: Option<NaiveDate>) -> Self {
        value.map_or_else(|| Self::Text(String::new()), Self::Day)
    }

    pub fn said(&self) -> Cow<'_, str> {
        match self {
            Self::Text(text) | Self::Number(text) => text.into(),
            Self::Day(day) => day.to_string().into(),
        }
    }
}

/// A value that goes in a cell.
pub trait Written {
    fn written(&self) -> Cow<'_, Cell>;
}

impl Written for String {
    fn written(&self) -> Cow<'_, Cell> {
        Cow::Owned(Cell::Text(self.clone()))
    }
}

impl Written for Cell {
    fn written(&self) -> Cow<'_, Cell> {
        Cow::Borrowed(self)
    }
}

/// Format 49 is text and 14 a day. The third style is for the names of the columns and the fourth
/// keeps a leading sign from starting a formula when edited.
const STYLES: &str = r#"<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0"/></cellStyleXfs><cellXfs count="5"><xf numFmtId="0" fontId="0"/><xf numFmtId="49" fontId="0" applyNumberFormat="1"/><xf numFmtId="49" fontId="1" applyNumberFormat="1" applyFont="1"/><xf numFmtId="49" fontId="0" applyNumberFormat="1" quotePrefix="1"/><xf numFmtId="14" fontId="0" applyNumberFormat="1"/></cellXfs></styleSheet>"#;
const HEAD: &str = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>"#;
const MAIN: &str = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";

/// One sheet. The first row holds the names of the columns and stays in view; `widths` is the
/// width of each column in characters.
pub struct Leaf<'a, C> {
    pub name: &'a str,
    pub widths: &'a [u32],
    pub rows: &'a [Vec<C>],
}

/// Builds a file with one sheet.
pub fn workbook<C: Written>(sheet: &str, widths: &[u32], rows: &[Vec<C>]) -> Result<Vec<u8>> {
    book(&[Leaf { name: sheet, widths, rows }])
}

/// Builds a file with several sheets.
pub fn book<C: Written>(leaves: &[Leaf<C>]) -> Result<Vec<u8>> {
    let (mut types, mut links, mut sheets) = (TYPES.to_owned(), LINKS.to_owned(), String::new());
    for (at, leaf) in leaves.iter().enumerate() {
        let at = at + 1;
        types.push_str(&format!(r#"<Override PartName="/xl/worksheets/sheet{at}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>"#));
        links.push_str(&format!(r#"<Relationship Id="rId{at}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{at}.xml"/>"#));
        let name = escaped(leaf.name);
        sheets.push_str(&format!(r#"<sheet name="{name}" sheetId="{at}" r:id="rId{at}"/>"#));
    }
    let book = format!(
        r#"<workbook xmlns="{MAIN}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>{sheets}</sheets></workbook>"#
    );
    let mut zip = ZipWriter::new(Cursor::new(Vec::new()));
    let mut add = |name: &str, part: &str| -> Result<()> {
        zip.start_file(name, SimpleFileOptions::default()).map_err(Error::internal)?;
        zip.write_all(HEAD.as_bytes())?;
        Ok(zip.write_all(part.as_bytes())?)
    };
    add("[Content_Types].xml", &(types + "</Types>"))?;
    add("_rels/.rels", ROOT)?;
    add("xl/workbook.xml", &book)?;
    add("xl/_rels/workbook.xml.rels", &(links + "</Relationships>"))?;
    add("xl/styles.xml", STYLES)?;
    for (at, leaf) in leaves.iter().enumerate() {
        add(&format!("xl/worksheets/sheet{}.xml", at + 1), &cells(leaf.widths, leaf.rows))?;
    }
    Ok(zip.finish().map_err(Error::internal)?.into_inner())
}

fn cells<C: Written>(widths: &[u32], rows: &[Vec<C>]) -> String {
    let mut out = format!(
        r#"<worksheet xmlns="{MAIN}"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>"#
    );
    for (at, width) in widths.iter().enumerate() {
        let at = at + 1;
        out.push_str(&format!(
            r#"<col min="{at}" max="{at}" width="{width}" style="1" customWidth="1"/>"#
        ));
    }
    out.push_str("</cols><sheetData>");
    for (line, row) in rows.iter().enumerate() {
        out.push_str(&format!(r#"<row r="{}">"#, line + 1));
        for (at, cell) in row.iter().enumerate() {
            let place = format!("{}{}", letters(at), line + 1);
            out.push_str(&match cell.written().as_ref() {
                Cell::Text(text) if text.is_empty() => continue,
                Cell::Number(number) => format!(r#"<c r="{place}"><v>{number}</v></c>"#),
                Cell::Day(day) => format!(r#"<c r="{place}" s="4"><v>{}</v></c>"#, serial(*day)),
                Cell::Text(text) => {
                    let style = match line {
                        0 => 2,
                        _ if text.starts_with(['=', '+', '-', '@', '\'']) => 3,
                        _ => 1,
                    };
                    let text = escaped(fitting(text));
                    format!(
                        r#"<c r="{place}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>"#
                    )
                }
            });
        }
        out.push_str("</row>");
    }
    out.push_str("</sheetData></worksheet>");
    out
}

/// Days since the one that Excel counts from.
fn serial(day: NaiveDate) -> i64 {
    day.signed_duration_since(NaiveDate::from_ymd_opt(1899, 12, 30).unwrap_or_default()).num_days()
}

/// What fits in a cell. Excel says that a file with more is damaged.
const FITS: usize = 32_767;

fn fitting(text: &str) -> &str {
    if text.len() <= FITS {
        return text;
    }
    let mut units = 0;
    let end = text.char_indices().find(|(_, c)| {
        units += c.len_utf16();
        units > FITS
    });
    end.map_or(text, |(at, _)| &text[..at])
}

/// Name of a column, `A` for the first one and `AA` after `Z`.
fn letters(at: usize) -> String {
    let letter = |n: usize| char::from(b'A' + u8::try_from(n % 26).unwrap_or(0));
    if at < 26 { letter(at).to_string() } else { format!("{}{}", letter(at / 26 - 1), letter(at)) }
}

fn escaped(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for c in text.chars() {
        match c {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            c if c.is_control() && !matches!(c, '\n' | '\t') => {}
            c => out.push(c),
        }
    }
    out
}
