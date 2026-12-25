//! Words of PDF files. Runs only inside the reading process.

use std::{
    fmt,
    panic::{AssertUnwindSafe, catch_unwind},
};

use pdf_extract::{ConvertToFmt, Document, PlainTextOutput, output_doc_page};

use super::{MAX_PAGE_CHARS, MAX_PAGES};

/// The text of each page and whether all of it could be read.
///
/// A damaged page does not spoil the others: it stays empty and says that it is incomplete.
pub(super) fn pages(bytes: &[u8]) -> Result<Vec<(String, bool)>, &'static str> {
    let mut document = Document::load_mem(bytes).map_err(|_| "PDF_UNREADABLE")?;
    // Many certificates are locked against changes with an empty password, and still open.
    if document.is_encrypted() && document.decrypt("").is_err() {
        return Err("PDF_ENCRYPTED");
    }
    let numbers: Vec<u32> = document.get_pages().into_keys().collect();
    if numbers.is_empty() {
        return Err("PDF_WITHOUT_PAGES");
    }
    if numbers.len() > MAX_PAGES {
        return Err("PDF_PAGE_LIMIT");
    }
    let pages: Vec<_> = numbers.into_iter().map(|number| page(&document, number)).collect();
    let nothing = pages.iter().all(|(text, whole)| !whole && text.trim().is_empty());
    if nothing { Err("PDF_UNREADABLE") } else { Ok(pages) }
}

fn page(document: &Document, number: u32) -> (String, bool) {
    let mut text = String::new();
    let read = catch_unwind(AssertUnwindSafe(|| {
        let mut output = PlainTextOutput::new(Sheet(&mut text));
        output_doc_page(document, &mut output, number).is_ok()
    }));
    (text, read.unwrap_or(false))
}

/// Keeps the beginning of a page and refuses the rest, so no page can fill the memory.
struct Sheet<'a>(&'a mut String);

impl fmt::Write for Sheet<'_> {
    fn write_str(&mut self, text: &str) -> fmt::Result {
        if self.0.len() > 4 * MAX_PAGE_CHARS {
            return Err(fmt::Error);
        }
        self.0.push_str(text);
        Ok(())
    }
}

impl ConvertToFmt for Sheet<'_> {
    type Writer = Self;
    fn convert(self) -> Self {
        self
    }
}
