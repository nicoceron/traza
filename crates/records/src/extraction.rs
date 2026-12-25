//! Values that a person noted from a document, each with the exact place it was read from.
//!
//! A value keeps whose word it is. Accepting it, or finding other evidence that agrees, never
//! turns a declaration into an official record.

use serde::{Deserialize, Serialize};
use traza_cases::{
    Cases,
    citation::{ExtractionReview, Locator, LocatorMethod},
    digest_of, folder, request_hash,
};
use traza_db::{Event, Key, Tx};
use traza_kit::{
    At, Check, Digest, Error, Identifier, List, Page, Result, Rule, Str, choice, digest, rule,
};

use crate::{
    chain::{self, Chained, stamp, unsealed},
    document::{self, Document, Reason, Source, altered, put_content},
    judgement::{Corroboration, Judgement, judge},
    link::{Link, LinkKind},
    place::{Quote, locate},
    reader::{MAX_PAGE_CHARS, MAX_PAGES},
    receipt::{self, Resource},
    slug::Slug,
};

pub type Label = Str<1, 200>;
pub type Value = Str<1, 1000>;

choice! {
    pub enum ValueKind {
        Text = "text" => "Texto",
        Date = "date" => "Fecha",
        Number = "number" => "Número",
        Identifier = "identifier" => "Identificación",
        Percentage = "percentage" => "Porcentaje",
    }
}

fn text_kind() -> ValueKind {
    ValueKind::Text
}

choice! {
    pub enum Processing {
        Extracted = "extracted_value" => "Copiado del texto",
        Transcribed = "analyst_transcription" => "Transcrito a mano",
    }
}

/// A value to note, tied to the version of the document the person was reading.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Record {
    pub document_id: Identifier,
    pub document_revision: i64,
    pub document_sha256: Digest,
    pub page_number: u32,
    pub method: LocatorMethod,
    #[serde(default)]
    pub start: Option<usize>,
    #[serde(default)]
    pub end: Option<usize>,
    pub quote: Quote,
    pub label: Label,
    pub value: Value,
    #[serde(default = "text_kind")]
    pub value_kind: ValueKind,
    #[serde(default)]
    pub request_field_id: Option<Slug>,
}

impl Check for Record {
    fn check(&self) -> Result<(), Rule> {
        let spanned = self.method == LocatorMethod::Span;
        let marks = [self.start.is_some(), self.end.is_some()];
        rule!(marks.iter().all(|mark| *mark == spanned), "LOCATOR_SPAN_INCONSISTENT", "start");
        if let (Some(start), Some(end)) = (self.start, self.end) {
            let within = end > start && end - start <= Quote::MAX && end <= MAX_PAGE_CHARS;
            rule!(within, "LOCATOR_SPAN_INVALID", "end");
        }
        let page = (1..=MAX_PAGES).contains(&(self.page_number as usize));
        rule!(page, "PAGE_NUMBER_INVALID", "page_number");
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Correct {
    pub expected_revision: i64,
    pub expected_sha256: Digest,
    pub replacement: Record,
    pub reason: Reason,
}

impl Check for Correct {
    fn check(&self) -> Result<(), Rule> {
        self.replacement.check()
    }
}

/// One version of a value. Its words are kept apart, as those of the document.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Extraction {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub extraction_id: Identifier,
    pub revision: i64,
    pub case_id: Identifier,
    pub document_id: Identifier,
    pub provenance: Source,
    pub processing: Processing,
    pub locator: Locator,
    pub label: Label,
    pub value_sha256: Digest,
    pub value_kind: ValueKind,
    pub request_field_id: Option<Slug>,
    pub review: ExtractionReview,
    pub corroboration: Corroboration,
    #[serde(default)]
    pub links: List<Link, 10>,
    #[serde(default)]
    pub rationale: Str<0, 2000>,
    pub recorded_by: Identifier,
    pub updated_by: String,
    pub updated_at: At,
    pub previous_sha256: Option<Digest>,
    pub sha256: Digest,
}

impl Chained for Extraction {
    const TABLE: &'static str = "document_extraction_revision";
    const ID: &'static str = "extraction_id";
    const COLUMNS: &'static [(&'static str, &'static str)] = &[
        ("tenant_id", "$.tenant_id"),
        ("extraction_id", "$.extraction_id"),
        ("revision", "$.revision"),
        ("case_id", "$.case_id"),
        ("document_id", "$.document_id"),
        ("review", "$.review"),
        ("corroboration", "$.corroboration"),
        ("actor_id", "$.updated_by"),
        ("sha256", "$.sha256"),
    ];
    const LIMIT: usize = 32_768;

    fn missing() -> Error {
        Error::missing("EXTRACTION_NOT_FOUND", "Ese dato no existe o no tienes acceso.")
    }
    fn damaged() -> Error {
        Error::integrity(
            "EXTRACTION_INTEGRITY_INVALID",
            "El historial guardado de este dato no es válido.",
        )
    }
    fn too_large() -> Error {
        Error::invalid("EXTRACTION_TOO_LARGE", "El registro de este dato es demasiado grande.")
    }
    stamp!();
}

/// A value with its words, while its document keeps them.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExtractionView {
    pub extraction: Extraction,
    pub quote: Option<String>,
    pub value: Option<String>,
}

impl ExtractionView {
    /// Whether its words went away with the document. Only the record of who noted it remains.
    pub fn erased(&self) -> bool {
        self.value.is_none()
    }
}

pub(crate) fn view(tx: &Tx, extraction: Extraction) -> Result<ExtractionView> {
    let words = |kind: &str, sha: &Digest| -> Result<Option<String>> {
        let (document, id) = (&extraction.document_id, &extraction.extraction_id);
        // Corrections name their words by content. The first version used only its identifier.
        let text = match document::content(tx, document, kind, &format!("{id}@{sha}"))? {
            Some(text) => Some(text),
            None => document::content(tx, document, kind, id)?,
        };
        if text.as_ref().is_some_and(|text| digest(text) != **sha) {
            return Err(altered());
        }
        Ok(text)
    };
    let quote = words("quote", &extraction.locator.quote_sha256)?;
    let value = words("value", &extraction.value_sha256)?;
    if quote.is_none() != value.is_none() {
        return Err(altered());
    }
    Ok(ExtractionView { extraction, quote, value })
}

fn open(tx: &Tx, id: &str, permission: &str) -> Result<Extraction> {
    tx.require(permission)?;
    let extraction: Extraction = chain::load(tx, id, None)?;
    folder::visible(tx, &extraction.case_id)?;
    Ok(extraction)
}

pub fn get(tx: &Tx, id: &str, revision: Option<i64>) -> Result<ExtractionView> {
    let newest = open(tx, id, "case:read")?;
    match revision {
        Some(number) if number != newest.revision => view(tx, chain::load(tx, id, Some(number))?),
        _ => view(tx, newest),
    }
}

pub fn history(
    tx: &Tx,
    id: &str,
    before: Option<i64>,
    limit: usize,
) -> Result<Page<ExtractionView>> {
    open(tx, id, "case:read")?;
    viewed(tx, chain::history(tx, id, before, limit)?)
}

fn viewed(tx: &Tx, page: Page<Extraction>) -> Result<Page<ExtractionView>> {
    let items = page.items.into_iter().map(|item| view(tx, item)).collect::<Result<_>>()?;
    Ok(Page { items, next_cursor: page.next_cursor })
}

/// Which values to list.
#[derive(Debug, Clone, Copy)]
pub enum Of<'a> {
    Case(&'a str),
    Document(&'a str),
}

pub fn list(tx: &Tx, of: Of<'_>, after: &str, limit: usize) -> Result<Page<ExtractionView>> {
    tx.require("case:read")?;
    let only = match of {
        Of::Case(case) => {
            folder::visible(tx, case)?;
            ("case_id", case)
        }
        Of::Document(id) => {
            document::open(tx, id)?;
            ("document_id", id)
        }
    };
    viewed(tx, chain::newest(tx, Some(only), after, limit)?)
}

/// Every value of a case, in reading order.
pub(crate) fn of_case(tx: &Tx, case: &str) -> Result<Vec<ExtractionView>> {
    let mut found = list(tx, Of::Case(case), "", 2000)?.items;
    found.sort_by(|a, b| {
        let place = |view: &ExtractionView| {
            let at = &view.extraction.locator;
            (view.extraction.document_id.clone(), at.page_number, at.start)
        };
        place(a).cmp(&place(b))
    });
    Ok(found)
}

const fn processing(method: LocatorMethod) -> Processing {
    match method {
        LocatorMethod::Span => Processing::Extracted,
        LocatorMethod::Manual => Processing::Transcribed,
    }
}

fn event(kind: &str, verb: &str, extraction: &Extraction) -> Event {
    Event::new(kind, verb, "case", &extraction.case_id)
        .reason("tenant_document")
        .meta("extraction_id", &extraction.extraction_id)
}

/// Notes a value once per key.
pub fn record(tx: &Tx, body: &Record, key: &Key) -> Result<ExtractionView> {
    tx.require("case:write")?;
    let request = request_hash("extraction.record", body);
    if let Some(done) = receipt::find(tx, key.as_str(), &request)? {
        return get(tx, &done.resource_id, Some(done.revision));
    }
    let (document, locator) = locate(tx, body)?;
    let person = tx.principal_id()?;
    let extraction = Extraction {
        schema_version: "document-extraction/1".into(),
        tenant_id: document.tenant_id.clone(),
        extraction_id: traza_cases::ident(&tx.id("extraction"))?,
        revision: 1,
        case_id: document.case_id.clone(),
        document_id: document.document_id.clone(),
        provenance: document.provenance,
        processing: processing(body.method),
        locator,
        label: body.label.clone(),
        value_sha256: digest_of(&body.value)?,
        value_kind: body.value_kind,
        request_field_id: body.request_field_id.clone(),
        review: ExtractionReview::Unreviewed,
        corroboration: Corroboration::None,
        links: List::default(),
        rationale: Str::default(),
        recorded_by: traza_cases::ident(person)?,
        updated_by: person.into(),
        updated_at: tx.now(),
        previous_sha256: None,
        sha256: unsealed()?,
    };
    let saved = chain::save(tx, &extraction)?;
    let (of, id) = (&saved.document_id, &saved.extraction_id);
    put_content(tx, of, "quote", id, body.quote.as_str())?;
    put_content(tx, of, "value", id, &body.value)?;
    receipt::keep(tx, key, &request, "extraction.record", (Resource::Extraction, id, 1))?;
    tx.audit(
        event("document.value_recorded", "case:write", &saved)
            .meta("document_id", of)
            .meta("page_number", body.page_number)
            .meta("processing", saved.processing)
            .meta("sha256", &saved.sha256),
    )?;
    view(tx, saved)
}

fn changed() -> Error {
    Error::conflict(
        "EXTRACTION_VERSION_CONFLICT",
        "Otra persona cambió este dato mientras lo mirabas. Ábrelo de nuevo.",
    )
}

/// Replaces a value. Earlier reviews do not carry over, and whoever corrects it owns it now.
pub fn correct(tx: &Tx, id: &str, body: &Correct, key: &Key) -> Result<ExtractionView> {
    tx.require("case:write")?;
    let request = request_hash(&format!("extraction.correct:{id}"), body);
    if let Some(done) = receipt::find(tx, key.as_str(), &request)? {
        return get(tx, id, Some(done.revision));
    }
    let prior = open(tx, id, "case:write")?;
    if (prior.revision, &prior.sha256) != (body.expected_revision, &body.expected_sha256) {
        return Err(changed());
    }
    let with = &body.replacement;
    if with.document_id != prior.document_id {
        return Err(Error::invalid(
            "EXTRACTION_SOURCE_INVALID",
            "Una corrección tiene que salir del mismo documento.",
        ));
    }
    let (_, locator) = locate(tx, with)?;
    let mut next = chain::next(tx, &prior)?;
    next.locator = locator;
    next.label = with.label.clone();
    next.value_sha256 = digest_of(&with.value)?;
    next.value_kind = with.value_kind;
    next.request_field_id = with.request_field_id.clone();
    let facts = |of: &Extraction| {
        (
            of.locator.clone(),
            of.label.clone(),
            of.value_sha256.clone(),
            of.value_kind,
            of.request_field_id.clone(),
        )
    };
    if facts(&next) == facts(&prior) {
        return Err(Error::invalid("EXTRACTION_UNCHANGED", "No cambiaste nada del dato."));
    }
    next.processing = processing(with.method);
    next.review = ExtractionReview::Unreviewed;
    next.corroboration = Corroboration::None;
    next.links = List::default();
    next.rationale = Str::clip(&*body.reason);
    next.recorded_by = traza_cases::ident(tx.principal_id()?)?;
    let saved = chain::save(tx, &next)?;
    for (kind, text) in [("quote", with.quote.as_str()), ("value", with.value.as_str())] {
        let name = format!("{id}@{}", digest(&text));
        match document::content(tx, &saved.document_id, kind, &name)? {
            None => put_content(tx, &saved.document_id, kind, &name, text)?,
            Some(kept) if kept == text => {}
            Some(_) => return Err(altered()),
        }
    }
    let left = (Resource::Extraction, id, saved.revision);
    receipt::keep(tx, key, &request, "extraction.correct", left)?;
    tx.audit(
        event("document.value_corrected", "case:write", &saved)
            .meta("document_id", &saved.document_id)
            .meta("revision", saved.revision)
            .meta("previous_sha256", &prior.sha256)
            .meta("sha256", &saved.sha256),
    )?;
    view(tx, saved)
}

/// Records what another person thinks of a value.
pub fn review(
    tx: &Tx,
    cases: &Cases,
    id: &str,
    body: &Judgement,
    key: &Key,
) -> Result<ExtractionView> {
    tx.require("case:review")?;
    let request = request_hash(&format!("extraction.review:{id}"), body);
    if let Some(done) = receipt::find(tx, key.as_str(), &request)? {
        return get(tx, id, Some(done.revision));
    }
    let prior = open(tx, id, "case:review")?;
    if prior.revision != body.expected_revision {
        return Err(changed());
    }
    chain::load::<Document>(tx, &prior.document_id, None)?.released()?;
    if body.links.iter().any(|link| link.kind == LinkKind::Extraction && *link.reference_id == *id)
    {
        return Err(Error::invalid(
            "CORROBORATION_SELF_REFERENCE",
            "Un dato no puede respaldarse a sí mismo.",
        ));
    }
    let before = (prior.review, prior.corroboration, &prior.links);
    judge(tx, cases, &prior.case_id, &prior.recorded_by, body, before)?;
    let mut next = chain::next(tx, &prior)?;
    next.review = body.review;
    next.corroboration = body.corroboration;
    next.links = body.links.clone();
    next.rationale = Str::clip(&*body.rationale);
    let saved = chain::save(tx, &next)?;
    let left = (Resource::Extraction, id, saved.revision);
    receipt::keep(tx, key, &request, "extraction.review", left)?;
    tx.audit(
        event("document.value_reviewed", "case:review", &saved)
            .meta("revision", saved.revision)
            .meta("review", saved.review)
            .meta("corroboration", saved.corroboration)
            .meta("provenance", saved.provenance),
    )?;
    view(tx, saved)
}
