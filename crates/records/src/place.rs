//! The exact place of a document where something was read.

use serde::{Deserialize, Deserializer, Serialize};
use traza_cases::{citation::Locator, digest_of};
use traza_db::Tx;
use traza_kit::{Error, Result};

use crate::{
    document::{self, Document, Reading, page_key},
    extraction::Record,
    intake,
    reader::MAX_PAGES,
    request,
};

/// Words copied from a page. Kept exactly as they are, spaces included.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(transparent)]
pub struct Quote(String);

impl Quote {
    pub const MAX: usize = 2000;

    pub fn new(text: impl Into<String>) -> Result<Self, &'static str> {
        let text = text.into();
        if text.trim().is_empty() {
            Err("TEXT_REQUIRED")
        } else if text.chars().count() > Self::MAX {
            Err("TEXT_TOO_LONG")
        } else {
            Ok(Self(text))
        }
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }
}

impl<'de> Deserialize<'de> for Quote {
    fn deserialize<D: Deserializer<'de>>(source: D) -> Result<Self, D::Error> {
        Self::new(String::deserialize(source)?).map_err(serde::de::Error::custom)
    }
}

/// The part of `text` between two positions, counted in characters.
pub(crate) fn span(text: &str, start: usize, end: usize) -> Option<&str> {
    let mut marks = text.char_indices().map(|(at, _)| at).chain([text.len()]);
    let from = marks.nth(start)?;
    let to = if end == start { from } else { marks.nth(end - start - 1)? };
    text.get(from..to)
}

/// Checks a value against its document and describes the place it was read from.
pub(crate) fn locate(tx: &Tx, body: &Record) -> Result<(Document, Locator)> {
    let document = document::open_for(tx, &body.document_id, "case:write")?;
    if (document.revision, &document.sha256) != (body.document_revision, &body.document_sha256) {
        return Err(intake::changed());
    }
    document::usable(tx, &document)?;
    let pieces = document.pieces().unwrap_or(MAX_PAGES as u32);
    if body.page_number > pieces {
        return Err(Error::invalid("PAGE_NOT_FOUND", "Ese documento no tiene esa página.")
            .on("page_number"));
    }
    let mut page_text_sha256 = None;
    if let (Some(start), Some(end)) = (body.start, body.end) {
        if document.extraction.status != Reading::Completed {
            return Err(Error::conflict(
                "PAGE_TEXT_UNAVAILABLE",
                "Este documento no tiene texto para copiar. Escribe a mano lo que dice.",
            ));
        }
        let key = page_key(body.page_number);
        let text = document::content(tx, &document.document_id, "page", &key)?;
        let text = text.filter(|text| span(text, start, end) == Some(body.quote.as_str()));
        page_text_sha256 = Some(digest_of(&text.ok_or_else(|| {
            Error::conflict(
                "LOCATOR_TEXT_MISMATCH",
                "Esa frase no está en ese lugar de la página. Selecciónala de nuevo.",
            )
            .on("quote")
        })?)?);
    }
    if let Some(field) = &body.request_field_id {
        let known = match &document.request_id {
            Some(request) => request::load(tx, request, None)?.asks_for(field),
            None => false,
        };
        if !known {
            return Err(Error::invalid(
                "EXTRACTION_FIELD_INVALID",
                "Esa pregunta no hizo parte de la solicitud de este documento.",
            )
            .on("request_field_id"));
        }
    }
    let locator = Locator {
        document_id: document.document_id.clone(),
        object_sha256: document.object.sha256.clone(),
        page_number: body.page_number,
        method: body.method,
        start: body.start,
        end: body.end,
        page_text_sha256,
        quote_sha256: digest_of(&body.quote)?,
    };
    Ok((document, locator))
}
