//! A private file of a case and everything that happened to it.
//!
//! What stays for good is a chain of versions with states, dates and digests. The name of the
//! file, its text and the values read from it are kept apart, so removing the file really
//! removes what it said.

use serde::{Deserialize, Serialize};
use traza_cases::{folder, work::Provenance};
use traza_db::Tx;
use traza_kit::{At, Digest, Error, Identifier, Page, Result, Str, choice, digest, time};

use crate::{
    chain::{self, Chained, stamp},
    files::Stored,
    inspect::Media,
    slug::Slug,
};

/// Most files a case may hold, removed ones included.
pub const CASE_LIMIT: i64 = 200;

pub type Reason = Str<10, 2000>;

choice! {
    /// Whether a file may be opened.
    pub enum Quarantine {
        Received = "received" => "Recibido",
        Scanning = "scanning" => "Revisando el archivo",
        Clean = "clean" => "Disponible",
        Infected = "infected" => "Bloqueado",
        ScanUnavailable = "scan_unavailable" => "Sin revisar",
        DeletionPending = "deletion_pending" => "Eliminando",
        Deleted = "deleted" => "Eliminado",
    }
}

impl Quarantine {
    pub const fn removed(self) -> bool {
        matches!(self, Self::DeletionPending | Self::Deleted)
    }
}

choice! {
    pub enum Origin {
        Team = "customer_upload" => "Lo subió tu equipo",
        Counterparty = "counterparty_submission" => "Lo entregó la otra empresa",
    }
}

choice! {
    /// Whose word a file is. Reviewing it never turns it into an official record.
    pub enum Source {
        Own = "customer_record" => "Registro propio",
        Declared = "counterparty_declaration" => "Lo dice la otra empresa",
    }
}

impl From<Source> for Provenance {
    fn from(source: Source) -> Self {
        match source {
            Source::Own => Self::Customer,
            Source::Declared => Self::Counterparty,
        }
    }
}

choice! {
    pub enum ScanOutcome {
        Clean = "clean" => "Sin virus",
        Infected = "infected" => "Con virus",
        Unavailable = "unavailable" => "Sin revisar",
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Scan {
    pub outcome: ScanOutcome,
    #[serde(default)]
    pub engine: String,
    #[serde(default)]
    pub signature: String,
    #[serde(default)]
    pub reason_code: String,
    pub attempt: i64,
    pub scanned_at: At,
}

choice! {
    /// Whether Traza could read words in a file.
    pub enum Reading {
        NotStarted = "not_started" => "Sin leer",
        Queued = "queued" => "Por leer",
        Running = "running" => "Leyendo el texto",
        Completed = "completed" => "Texto leído",
        NoTextLayer = "no_text_layer" => "Sin texto",
        Failed = "failed" => "No se pudo leer",
        NotApplicable = "not_applicable" => "Imagen",
        Withdrawn = "withdrawn" => "Texto eliminado",
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TextSummary {
    pub status: Reading,
    pub page_count: Option<u32>,
    #[serde(default)]
    pub pages_with_text: u32,
    #[serde(default)]
    pub truncated_pages: Vec<u32>,
    #[serde(default)]
    pub reason_code: String,
    pub pages_sha256: Option<Digest>,
    pub completed_at: Option<At>,
}

impl TextSummary {
    pub fn new(status: Reading, reason: &str) -> Self {
        Self {
            status,
            page_count: None,
            pages_with_text: 0,
            truncated_pages: Vec::new(),
            reason_code: reason.into(),
            pages_sha256: None,
            completed_at: None,
        }
    }
}

/// The exact plan a person approved before a submitted file was removed.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RetentionBinding {
    pub plan_sha256: Digest,
    pub document_revision: i64,
    pub document_sha256: Digest,
    pub lifecycle_version: i64,
    pub retain_until: At,
    pub submission_id: Identifier,
    pub submission_sha256: Digest,
    pub content_inventory_sha256: Digest,
    pub linkage_sha256: Digest,
    pub content_bytes_removed: i64,
    pub extraction_revisions_retained: i64,
}

/// Who removed a file, when, why and what went with it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Deletion {
    pub requested_by: String,
    pub requested_at: At,
    pub reason: Reason,
    pub object_sha256: Digest,
    pub object_size_bytes: u64,
    pub content_rows_removed: i64,
    #[serde(default)]
    pub object_deleted: bool,
    #[serde(default)]
    pub object_deleted_at: Option<At>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub retention: Option<RetentionBinding>,
}

/// One version of a file: its state, never its name or its words.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Document {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub document_id: Identifier,
    pub revision: i64,
    pub case_id: Identifier,
    pub case_revision: i64,
    pub origin: Origin,
    pub provenance: Source,
    pub request_id: Option<Identifier>,
    pub requirement_key: Option<Slug>,
    pub display_name_sha256: Digest,
    pub media_type: Media,
    pub object: Stored,
    pub uploaded_by: String,
    pub uploaded_at: At,
    pub quarantine: Quarantine,
    pub scan: Option<Scan>,
    pub extraction: TextSummary,
    pub deletion: Option<Deletion>,
    pub updated_by: String,
    pub updated_at: At,
    pub previous_sha256: Option<Digest>,
    pub sha256: Digest,
}

pub(crate) const SCHEMA: &str = "tenant-document/1";

impl Chained for Document {
    const TABLE: &'static str = "document_revision";
    const ID: &'static str = "document_id";
    const COLUMNS: &'static [(&'static str, &'static str)] = &[
        ("tenant_id", "$.tenant_id"),
        ("document_id", "$.document_id"),
        ("revision", "$.revision"),
        ("case_id", "$.case_id"),
        ("request_id", "$.request_id"),
        ("quarantine", "$.quarantine"),
        ("extraction", "$.extraction.status"),
        ("actor_id", "$.updated_by"),
        ("sha256", "$.sha256"),
    ];
    const LIMIT: usize = 32_768;

    fn missing() -> Error {
        Error::missing("DOCUMENT_NOT_FOUND", "Ese documento no existe o no tienes acceso.")
    }
    fn damaged() -> Error {
        Error::integrity(
            "DOCUMENT_INTEGRITY_INVALID",
            "El historial guardado de este documento no es válido.",
        )
    }
    fn too_large() -> Error {
        Error::invalid("DOCUMENT_TOO_LARGE", "El registro de este documento es demasiado grande.")
    }
    stamp!();
}

impl Document {
    /// The number of pieces a value can be read from.
    pub fn pieces(&self) -> Option<u32> {
        if self.media_type.image() { Some(1) } else { self.extraction.page_count }
    }

    /// Fails unless the file passed its checks and was not removed.
    pub fn released(&self) -> Result<()> {
        if self.quarantine == Quarantine::Clean {
            return Ok(());
        }
        let why = match self.quarantine {
            Quarantine::DeletionPending | Quarantine::Deleted => "Este documento ya se eliminó.",
            Quarantine::Infected => {
                "Este archivo tiene un programa dañino. No se puede abrir; pídelo de nuevo."
            }
            _ => "Este archivo todavía se está revisando. Vuelve a intentarlo en un momento.",
        };
        Err(Error::conflict("DOCUMENT_NOT_RELEASED", why))
    }
}

/// A file with its name, while it has one.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DocumentView {
    pub document: Document,
    pub display_name: Option<String>,
    pub content_available: bool,
}

impl DocumentView {
    /// Its name, or words for a file that no longer has one.
    pub fn title(&self) -> &str {
        self.display_name.as_deref().unwrap_or("Documento eliminado")
    }

    /// Its name in a list to choose from. Files with the same name also say when each one came.
    pub(crate) fn title_among(&self, others: &[Self]) -> String {
        let title = self.title();
        if others.iter().filter(|other| other.title() == title).count() < 2 {
            return title.into();
        }
        format!("{title}, del {}", time::moment(self.document.uploaded_at))
    }
}

/// Whether the outside company already handed this file in.
pub(crate) fn submitted(tx: &Tx, document: &Document) -> Result<bool> {
    let Some(request) = &document.request_id else { return Ok(false) };
    tx.exists(
        "SELECT 1 FROM kyb_submission s, json_each(s.payload_json, '$.documents') d
         WHERE s.tenant_id = ? AND s.request_id = ? AND d.value ->> '$.document_id' = ?",
        (tx.tenant()?, request, &document.document_id),
    )
}

/// Whether a file belongs to the team: its own, or one the other company handed in. Until then
/// the company can still take it back, and nobody hears about those it took back.
pub(crate) fn ours(tx: &Tx, document: &Document) -> Result<bool> {
    Ok(document.request_id.is_none() || submitted(tx, document)?)
}

/// Fails unless the team may read a file and work with what it says.
pub(crate) fn usable(tx: &Tx, document: &Document) -> Result<()> {
    document.released()?;
    if ours(tx, document)? {
        return Ok(());
    }
    let why = "La otra empresa subió este archivo, pero todavía no ha enviado su respuesta.";
    Err(Error::conflict("DOCUMENT_NOT_RELEASED", why))
}

/// The words of one page.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PageText {
    pub document_id: Identifier,
    pub object_sha256: Digest,
    pub page_number: u32,
    pub page_count: u32,
    pub text: Option<String>,
    pub text_sha256: Digest,
    pub truncated: bool,
    pub available: bool,
}

/// Text kept apart from the versions, by kind: `name`, `page`, `quote` and `value`.
pub(crate) fn content(tx: &Tx, id: &str, kind: &str, key: &str) -> Result<Option<String>> {
    let row: Option<(String, String)> = tx.one(
        "SELECT text, text_sha256 FROM document_content
         WHERE tenant_id = ? AND document_id = ? AND kind = ? AND item_key = ?",
        (tx.tenant()?, id, kind, key),
        |row| Ok((row.get(0)?, row.get(1)?)),
    )?;
    let Some((text, sha)) = row else { return Ok(None) };
    if digest(&text) == sha { Ok(Some(text)) } else { Err(altered()) }
}

pub(crate) fn altered() -> Error {
    Error::integrity("CONTENT_INTEGRITY", "El texto guardado no es el mismo que se leyó.")
}

pub(crate) fn put_content(tx: &Tx, id: &str, kind: &str, key: &str, text: &str) -> Result<()> {
    tx.run(
        "INSERT INTO document_content VALUES (?, ?, ?, ?, ?, ?)",
        (tx.tenant()?, id, kind, key, text, digest(&text)),
    )?;
    Ok(())
}

pub(crate) fn page_key(number: u32) -> String {
    format!("{number:04}")
}

pub(crate) fn view(tx: &Tx, document: Document) -> Result<DocumentView> {
    let kept = !document.quarantine.removed();
    let display_name =
        if kept { content(tx, &document.document_id, "name", "name")? } else { None };
    if display_name.as_ref().is_some_and(|name| digest(name) != *document.display_name_sha256) {
        return Err(altered());
    }
    Ok(DocumentView { document, display_name, content_available: kept })
}

/// The newest version of a file of a case the person may open.
pub fn open(tx: &Tx, id: &str) -> Result<Document> {
    open_for(tx, id, "case:read")
}

pub(crate) fn open_for(tx: &Tx, id: &str, permission: &str) -> Result<Document> {
    tx.require(permission)?;
    let document: Document = chain::load(tx, id, None)?;
    folder::visible(tx, &document.case_id)?;
    Ok(document)
}

pub fn get(tx: &Tx, id: &str, revision: Option<i64>) -> Result<DocumentView> {
    let newest = open(tx, id)?;
    let removed = newest.quarantine.removed();
    let document = match revision {
        Some(number) if number != newest.revision => chain::load(tx, id, Some(number))?,
        _ => newest,
    };
    // An old version keeps its digests, but the words follow the newest state.
    if removed {
        return Ok(DocumentView { document, display_name: None, content_available: false });
    }
    view(tx, document)
}

pub fn history(tx: &Tx, id: &str, before: Option<i64>, limit: usize) -> Result<Page<Document>> {
    open(tx, id)?;
    chain::history(tx, id, before, limit)
}

/// Files of a case in the order of their identifiers.
pub fn list(tx: &Tx, case: &str, after: &str, limit: usize) -> Result<Page<DocumentView>> {
    tx.require("case:read")?;
    folder::visible(tx, case)?;
    let mut rows = tx.all(
        "SELECT document_id, revision FROM document_state
         WHERE tenant_id = ? AND case_id = ? AND document_id > ? ORDER BY document_id LIMIT ?",
        (tx.tenant()?, case, after, limit as i64 + 1),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, i64>(1)?)),
    )?;
    let more = rows.len() > limit;
    rows.truncate(limit);
    let next_cursor = rows.last().filter(|_| more).map(|(id, _)| id.clone());
    let items = rows.iter().map(|(id, revision)| current(tx, id, *revision));
    Ok(Page { items: items.collect::<Result<_>>()?, next_cursor })
}

/// Every file of a case, newest first.
pub(crate) fn of_case(tx: &Tx, case: &str) -> Result<Vec<DocumentView>> {
    let mut found = list(tx, case, "", CASE_LIMIT as usize)?.items;
    found.sort_by_key(|view| std::cmp::Reverse(view.document.uploaded_at));
    Ok(found)
}

fn current(tx: &Tx, id: &str, revision: i64) -> Result<DocumentView> {
    let document: Document = chain::load(tx, id, None)?;
    if document.revision != revision {
        return Err(Error::integrity(
            "DOCUMENT_STATE_DRIFT",
            "El estado de un documento no coincide con su historial.",
        ));
    }
    view(tx, document)
}

pub fn page(tx: &Tx, id: &str, number: u32) -> Result<PageText> {
    let document = open(tx, id)?;
    let read = matches!(document.extraction.status, Reading::Completed | Reading::NoTextLayer);
    if document.quarantine != Quarantine::Clean || !read {
        return Err(Error::conflict(
            "PAGE_TEXT_UNAVAILABLE",
            "Este documento todavía no tiene texto para mostrar.",
        ));
    }
    let count = document.extraction.page_count.unwrap_or(0);
    if !(1..=count).contains(&number) {
        return Err(no_page());
    }
    usable(tx, &document)?;
    let text = content(tx, id, "page", &page_key(number))?.ok_or_else(|| {
        Error::integrity("PAGE_TEXT_MISSING", "Falta el texto guardado de esa página.")
    })?;
    Ok(PageText {
        document_id: document.document_id,
        object_sha256: document.object.sha256,
        page_number: number,
        page_count: count,
        text_sha256: traza_cases::digest_of(&text)?,
        truncated: document.extraction.truncated_pages.contains(&number),
        available: true,
        text: Some(text),
    })
}

pub(crate) fn no_page() -> Error {
    Error::missing("PAGE_NOT_FOUND", "Ese documento no tiene esa página.")
}

/// Saves a version and keeps the list of pending work in step with it.
pub(crate) fn save(tx: &Tx, value: &Document) -> Result<Document> {
    let saved = chain::save(tx, value)?;
    if saved.revision == 1 {
        tx.run(
            "INSERT INTO document_state (tenant_id, document_id, case_id, request_id, revision,
                quarantine) VALUES (?, ?, ?, ?, ?, ?)",
            (
                &saved.tenant_id,
                &saved.document_id,
                &saved.case_id,
                &saved.request_id,
                saved.revision,
                saved.quarantine,
            ),
        )?;
    } else {
        tx.run(
            "UPDATE document_state SET revision = ?, quarantine = ?
             WHERE tenant_id = ? AND document_id = ?",
            (saved.revision, saved.quarantine, &saved.tenant_id, &saved.document_id),
        )?;
    }
    Ok(saved)
}
