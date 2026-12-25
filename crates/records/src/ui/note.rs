//! The form that notes a value: the sentence that supports it, what it is and what it says.

use std::collections::BTreeSet;

use serde::Deserialize;
use traza_cases::citation::LocatorMethod;
use traza_db::Tx;
use traza_kit::{Check, Digest, Error, Identifier, Result, text, unchecked};
use traza_web::{
    Html, ToHtml, html, options,
    ui::{self, Choice},
};

use crate::{
    document::{self, Document, Reading, Reason, page_key},
    extraction::{ExtractionView, Label, Record, Value, ValueKind},
    place::Quote,
    reader::MAX_PAGES,
    slug::Slug,
    template::Asked,
};

/// Names people often give to what they read in this kind of paper.
const USUAL: [&str; 7] = [
    "Fecha de vencimiento",
    "Fecha de expedición",
    "Representante legal",
    "NIT",
    "Objeto social",
    "Valor del contrato",
    "Capital suscrito",
];

/// What the form starts with.
pub(super) struct Draft<'a> {
    pub document: &'a Document,
    /// The page in view. Without one, the person says which page they read.
    pub page: Option<u32>,
    /// Whether that page has text to copy.
    pub copied: bool,
    /// Questions of the request that brought this document.
    pub asked: &'a [Asked],
    /// Names already used in the case.
    pub used: &'a [ExtractionView],
    /// The value being corrected.
    pub prior: Option<&'a ExtractionView>,
}

impl Draft<'_> {
    pub fn form(&self, action: &str) -> Html {
        let prior = self.prior.map(|view| &view.extraction);
        let by_hand = prior.is_some_and(|prior| prior.locator.method == LocatorMethod::Manual);
        let quote = self.prior.and_then(|view| view.quote.as_deref());
        let value = self.prior.and_then(|view| view.value.as_deref());
        let field = prior.and_then(|prior| prior.request_field_id.as_ref());
        let labels: BTreeSet<_> = self
            .used
            .iter()
            .map(|view| view.extraction.label.to_string())
            .chain(USUAL.map(Into::into))
            .collect();
        let sentence = if self.copied {
            "Selecciónala en la página o pégala tal como aparece."
        } else {
            "Escríbela tal como se lee en el documento."
        };
        ui::form(
            action,
            html! {
                (ui::hidden("version", self.document.revision))
                (ui::hidden("document_sha", &self.document.sha256))
                (ui::hidden("start", ""))
                @if let Some(prior) = prior {
                    (ui::hidden("prior", prior.revision))
                    (ui::hidden("prior_sha", &prior.sha256))
                }
                (self.place(prior.map(|prior| prior.locator.page_number)))
                (ui::textarea("quote", "La frase").maybe(quote).max(Quote::MAX).hint(sentence))
                @if self.copied {
                    (ui::check("manual", "La escribí a mano", by_hand,
                        Some("Para un sello, una firma o algo que no se puede seleccionar.")))
                }
                (ui::text("label", "Qué dato es").maybe(prior.map(|prior| &prior.label)).max(200)
                    .placeholder("Fecha de vencimiento").suggest(labels))
                (ui::text("value", "Qué dice").maybe(value).max(1000).placeholder("3 de marzo de 2027"))
                (ui::select("value_kind", "Tipo de dato", options!(ValueKind))
                    .value(prior.map_or(ValueKind::Text, |prior| prior.value_kind)))
                @if !self.asked.is_empty() {
                    (ui::select("request_field_id", "Pregunta del formulario que responde",
                        self.asked.iter().map(|asked| Choice::new(&*asked.field_id, &*asked.label)).collect())
                        .maybe(field).placeholder("Ninguna").optional())
                }
                @if prior.is_some() {
                    (ui::textarea("reason", "Qué estaba mal").max(2000).hint("Al menos 10 caracteres."))
                    p.muted { "La corrección queda en el historial y otra persona vuelve a revisar el dato." }
                }
                div.row {
                    button.btn.main type="submit" {
                        @if prior.is_some() { "Guardar corrección" } @else { "Guardar dato" }
                    }
                    @if let Some(prior) = prior {
                        a.btn.quiet href=(super::href(&prior.case_id, &format!("valores/{}", prior.extraction_id))) {
                            "Dejarlo como está"
                        }
                    }
                }
            },
        )
    }

    /// The page the sentence is on. Only a file whose pages Traza cannot show asks for it.
    fn place(&self, prior: Option<u32>) -> Html {
        match self.page {
            Some(page) => ui::hidden("page_number", page),
            None => ui::number("page_number", "Página")
                .value(prior.unwrap_or(1))
                .between(Some(1), Some(self.document.pieces().unwrap_or(MAX_PAGES as u32)))
                .to_html(),
        }
    }
}

/// What the form sends.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Noted {
    version: i64,
    document_sha: Digest,
    page_number: u32,
    /// Where the selection began, when the sentence was selected instead of pasted.
    start: Option<usize>,
    quote: String,
    #[serde(default)]
    manual: bool,
    label: Label,
    value: Value,
    value_kind: ValueKind,
    request_field_id: Option<Slug>,
    pub prior: Option<i64>,
    pub prior_sha: Option<Digest>,
    pub reason: Option<Reason>,
}
unchecked!(Noted);

impl Noted {
    /// The value tied to the exact place of its sentence.
    pub fn record(&self, tx: &Tx, id: &Identifier) -> Result<Record> {
        let document = document::open(tx, id)?;
        // Browsers send line breaks their own way.
        let mut quote = self.quote.replace("\r\n", "\n").trim().to_owned();
        let mut place = None;
        if document.extraction.status == Reading::Completed && !self.manual {
            let page = document::content(tx, id, "page", &page_key(self.page_number))?;
            let page = page.ok_or_else(document::no_page)?;
            // A scanned page among others has nothing to copy.
            if !page.trim().is_empty() {
                let (start, end) = self.find(&page, &quote)?;
                quote = page.chars().skip(start).take(end - start).collect();
                place = Some((start, end));
            }
        }
        let record = Record {
            document_id: id.clone(),
            document_revision: self.version,
            document_sha256: self.document_sha.clone(),
            page_number: self.page_number,
            method: if place.is_some() { LocatorMethod::Span } else { LocatorMethod::Manual },
            start: place.map(|(start, _)| start),
            end: place.map(|(_, end)| end),
            quote: Quote::new(quote)
                .map_err(|code| Error::refused(Some("quote".into()), "FIELD_REQUIRED", code))?,
            label: self.label.clone(),
            value: self.value.clone(),
            value_kind: self.value_kind,
            request_field_id: self.request_field_id.clone(),
        };
        record.check()?;
        Ok(record)
    }

    fn find(&self, page: &str, quote: &str) -> Result<(usize, usize)> {
        let found = occurrences(page, quote);
        let selected = found.iter().find(|(start, _)| Some(*start) == self.start);
        match (selected, found.as_slice()) {
            (Some(place), _) | (None, [place]) => Ok(*place),
            (None, []) => Err(Error::invalid(
                "LOCATOR_TEXT_MISMATCH",
                format!(
                    "Esa frase no está en el texto de la página {}. Cópiala tal como aparece, o marca que la escribiste a mano.",
                    self.page_number
                ),
            )
            .on("quote")),
            (None, several) => Err(Error::invalid(
                "LOCATOR_TEXT_REPEATED",
                format!(
                    "Esa frase aparece {} veces en la página. Copia unas palabras más para saber cuál es.",
                    several.len()
                ),
            )
            .on("quote")),
        }
    }
}

/// Every place of `page` that says `quote`, in characters. Copying a text often changes its
/// spaces and line breaks, so those do not count.
fn occurrences(page: &str, quote: &str) -> Vec<(usize, usize)> {
    let mut plain = String::with_capacity(page.len());
    let mut places = Vec::new();
    for (at, letter) in page.chars().enumerate() {
        if !letter.is_whitespace() {
            plain.push(letter);
            places.push(at);
        } else if plain.chars().next_back().is_some_and(|last| last != ' ') {
            plain.push(' ');
            places.push(at);
        }
    }
    let wanted = quote.split_whitespace().collect::<Vec<_>>().join(" ");
    let length = wanted.chars().count();
    if length == 0 {
        return Vec::new();
    }
    let mut found = Vec::new();
    let (mut read, mut before) = (0, 0);
    for (byte, _) in plain.match_indices(&wanted) {
        before += plain[read..byte].chars().count();
        read = byte;
        found.push((places[before], places[before + length - 1] + 1));
    }
    found
}

/// A page with every noted value marked where it was read. Each mark leads to its value.
pub(super) fn marked(page: &str, values: &[ExtractionView], number: u32, case: &str) -> Html {
    let marks: Vec<_> = page.char_indices().map(|(at, _)| at).chain([page.len()]).collect();
    let mut spans: Vec<_> = values
        .iter()
        .filter(|view| view.extraction.locator.page_number == number)
        .filter_map(|view| {
            let place = &view.extraction.locator;
            Some((*marks.get(place.start?)?, *marks.get(place.end?)?, view))
        })
        .collect();
    spans.sort_by_key(|(start, end, _)| (*start, std::cmp::Reverse(*end)));
    let mut parts = Vec::new();
    let mut at = 0;
    for (start, end, view) in spans {
        // Two values can share part of a sentence. The words are never drawn twice.
        let start = start.max(at);
        if end <= start {
            continue;
        }
        let item = &view.extraction;
        let value = view.value.as_deref().unwrap_or_default();
        parts.push(html! { (&page[at..start]) });
        parts.push(html! {
            mark id={ "dato-" (item.extraction_id) } {
                a href=(super::href(case, &format!("valores/{}", item.extraction_id)))
                    title={ (item.label) ", " (text::excerpt(value, 80)) } { (&page[start..end]) }
            }
        });
        at = end;
    }
    html! { @for part in &parts { (part) } (&page[at..]) }
}
