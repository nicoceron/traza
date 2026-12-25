//! A report as a document that someone reads: its question, its answer and what supports it.
//!
//! [`compose`] writes it once from the data of the report. [`html`] sets it as a page and as a
//! file, and [`pdf`] sets the same content on paper.

pub mod blocks;
mod chart;
mod compose;
mod contents;
mod evidence;
pub mod html;
mod kinds;
mod markup;
pub mod pdf;
pub mod words;

pub use compose::{charge, compose, result};
pub use contents::Contents;
pub use evidence::source;

use traza_cases::Cases;
use traza_db::Names;
use traza_kit::{At, sha256};
use traza_web::{Html, html};

/// A report ready to be set.
pub struct Paper {
    /// Workspace that signs it.
    pub issuer: String,
    /// What kind of document it is, such as `Informe de contraparte`.
    pub kind: &'static str,
    /// Version of the case and day of issue.
    pub edition: String,
    pub title: String,
    pub parts: Vec<Part>,
}

/// One part of the document. Its name hangs in the margin.
pub struct Part {
    pub name: &'static str,
    pub body: Html,
}

/// What the document needs to know besides the data of the report.
pub struct Frame<'a> {
    pub cases: &'a Cases,
    pub names: &'a Names,
    pub workspace: &'a str,
    /// When it was issued and who asked for it. Nothing while it is only a preview.
    pub issued: Option<(At, &'a str)>,
}

/// Digest of the way reports are set. It changes when their look or their layout does.
pub fn style() -> String {
    sha256([html::style().as_bytes(), pdf::TEMPLATE.as_bytes()].concat())
}

/// What a person wrote, with its own paragraphs.
fn prose(text: &str) -> Html {
    let text = text.replace("\r\n", "\n");
    let parts = text.split("\n\n").filter(|part| !part.trim().is_empty());
    html! { @for part in parts { p { (lines(part)) } } }
}

/// What a person wrote inside a cell or beside a name, with its own lines.
fn lines(text: &str) -> Html {
    let lines = text.lines().filter(|line| !line.trim().is_empty()).enumerate();
    html! { @for (index, line) in lines { @if index > 0 { br; } (line) } }
}
