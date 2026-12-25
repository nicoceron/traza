//! Removing what a counterparty handed in, once the time to keep it is over.
//!
//! A person first sees a plan: what will be erased and everything that prevents it. Removing
//! needs that exact plan, so nothing that changed in between is erased by surprise. Whoever does
//! this may work on cases they cannot open, so nothing here shows a name or the text of a file.

use serde::{Deserialize, Serialize};
use traza_cases::{
    lifecycle::{self, Access, Lifecycle},
    request_hash,
};
use traza_db::{Key, Tx};
use traza_kit::{
    At, Digest, Error, Identifier, Page, Result, canonical, choice, digest, sha256, unchecked,
};

use crate::{
    chain,
    document::{self, Document, DocumentView, Reason, RetentionBinding},
    extraction::Extraction,
    intake::{self, event},
    receipt::{self, Receipt, Resource},
    request,
    submission::Submission,
};

const MAX_ROWS: i64 = 10_000;
const MAX_TEXT: i64 = 32 * 1024 * 1024;
const MAX_REVISIONS: i64 = 5_000;

choice! {
    /// Something that keeps a file from being removed.
    pub enum Blocker {
        CaseOpen = "CASE_ACCESS_NOT_RESTRICTED" => "El caso sigue abierto. Primero restringe su acceso en la pestaña Casos.",
        NoDeadline = "RETENTION_DEADLINE_NOT_SET" => "El caso no tiene fecha hasta la que se conserva. Ponla en la pestaña Casos.",
        NotDue = "RETENTION_NOT_DUE" => "Todavía no llega la fecha hasta la que se conserva el caso.",
        Held = "ACTIVE_HOLD" => "Hay una orden de conservar todo lo de este caso.",
        Removed = "DOCUMENT_ALREADY_REMOVED" => "Este documento ya se eliminó.",
        TooMuch = "DOCUMENT_RETENTION_INVENTORY_LIMIT" => "El historial de este documento es demasiado largo para eliminarlo desde aquí.",
        NotSubmitted = "SUBMITTED_DOCUMENT_REQUIRED" => "La otra empresa todavía no lo ha entregado.",
    }
}

/// What would be erased today and what prevents it. Its digest names this exact state.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Plan {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub case_id: Identifier,
    pub document_id: Identifier,
    pub document_revision: i64,
    pub document_sha256: Digest,
    pub object_sha256: Digest,
    pub object_size_bytes: u64,
    pub lifecycle_version: i64,
    pub retain_until: Option<At>,
    pub submission_id: Option<Identifier>,
    pub submission_sha256: Option<Digest>,
    pub content_rows: i64,
    pub content_bytes: i64,
    pub extraction_revisions: i64,
    pub document_revisions: i64,
    pub active_holds: i64,
    pub content_inventory_sha256: Option<Digest>,
    pub linkage_sha256: Option<Digest>,
    pub eligible: bool,
    pub blockers: Vec<Blocker>,
    pub sha256: Digest,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Retire {
    pub expected_revision: i64,
    pub plan_sha256: Digest,
    pub confirm_document_id: Identifier,
    pub reason: Reason,
}
unchecked!(Retire);

fn damaged() -> Error {
    Error::integrity(
        "DOCUMENT_RETENTION_INTEGRITY",
        "Los registros de este documento no coinciden entre sí. No se eliminó nada.",
    )
}

/// The record of a file without its name or its words.
pub fn metadata(tx: &Tx, id: &str, revision: Option<i64>) -> Result<DocumentView> {
    tx.require("case:lifecycle")?;
    let document: Document = chain::load(tx, id, revision)?;
    lifecycle::get(tx, &document.case_id)?;
    Ok(DocumentView { document, display_name: None, content_available: false })
}

/// Files that counterparties brought to a case.
pub fn documents(tx: &Tx, case: &str, after: &str, limit: usize) -> Result<Page<DocumentView>> {
    lifecycle::get(tx, case)?;
    let mut rows = tx.all(
        "SELECT document_id, revision FROM document_state WHERE tenant_id = ? AND case_id = ?
           AND request_id IS NOT NULL AND document_id > ? ORDER BY document_id LIMIT ?",
        (tx.tenant()?, case, after, limit as i64 + 1),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, i64>(1)?)),
    )?;
    let more = rows.len() > limit;
    rows.truncate(limit);
    let next_cursor = rows.last().filter(|_| more).map(|(id, _)| id.clone());
    let items = rows.iter().map(|(id, revision)| metadata(tx, id, Some(*revision)));
    Ok(Page { items: items.collect::<Result<_>>()?, next_cursor })
}

/// A file a counterparty handed in, as whoever removes files sees it: by what was asked for,
/// never by its name.
pub struct Kept {
    pub document: Document,
    pub label: String,
    pub case_title: String,
    pub lifecycle: Lifecycle,
    /// What prevents removing it, before looking at its contents.
    pub blockers: Vec<Blocker>,
}

/// Most files listed at once. The oldest go first, because their time ends first.
pub const MAX_LISTED: usize = 500;

/// Files that counterparties handed in, in every case.
pub fn kept(tx: &Tx) -> Result<Vec<Kept>> {
    tx.require("case:lifecycle")?;
    let rows = tx.all(
        "SELECT s.document_id, c.title FROM document_state s
         JOIN cases_case c ON c.tenant_id = s.tenant_id AND c.case_id = s.case_id
         WHERE s.tenant_id = ? AND EXISTS (
            SELECT 1 FROM kyb_submission k, json_each(k.payload_json, '$.documents') d
            WHERE k.tenant_id = s.tenant_id AND k.request_id = s.request_id
              AND d.value ->> '$.document_id' = s.document_id)
         ORDER BY s.document_id LIMIT ?",
        (tx.tenant()?, MAX_LISTED as i64),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
    )?;
    rows.into_iter().map(|(id, case_title)| describe(tx, &id, case_title)).collect()
}

/// One file that a counterparty handed in.
pub fn kept_one(tx: &Tx, id: &str) -> Result<Kept> {
    tx.require("case:lifecycle")?;
    let title: Option<String> = tx.value(
        "SELECT c.title FROM document_state s
         JOIN cases_case c ON c.tenant_id = s.tenant_id AND c.case_id = s.case_id
         WHERE s.tenant_id = ? AND s.document_id = ? AND s.request_id IS NOT NULL",
        (tx.tenant()?, id),
    )?;
    describe(tx, id, title.ok_or_else(<Document as chain::Chained>::missing)?)
}

fn describe(tx: &Tx, id: &str, case_title: String) -> Result<Kept> {
    let document: Document = chain::load(tx, id, None)?;
    let lifecycle = lifecycle::get(tx, &document.case_id)?;
    let handed_in = document::submitted(tx, &document)?;
    Ok(Kept {
        blockers: blockers(&lifecycle, tx.now(), document.deletion.is_some(), handed_in),
        label: label(tx, &document)?,
        document,
        case_title,
        lifecycle,
    })
}

/// What the form called this file.
fn label(tx: &Tx, document: &Document) -> Result<String> {
    let Some(id) = &document.request_id else { return Ok("Archivo".into()) };
    let request = request::load(tx, id, None)?;
    let mut asked = request.requirements.documents.iter();
    let paper = asked.find(|paper| Some(&paper.document_key) == document.requirement_key.as_ref());
    Ok(paper.map_or_else(|| "Archivo".into(), |paper| paper.label.to_string()))
}

/// The receipt of a removal whose answer got lost on the way.
pub fn operation(tx: &Tx, key: &str, request: &Digest) -> Result<Receipt> {
    tx.require("case:lifecycle")?;
    let found = receipt::lookup(tx, key, request)?;
    if found.action != "document.retention" || found.resource_type != Resource::Document {
        return Err(Error::missing(
            "DOCUMENT_OPERATION_NOT_FOUND",
            "Esa operación no eliminó ningún documento.",
        ));
    }
    metadata(tx, &found.resource_id, Some(found.revision))?;
    Ok(found)
}

/// Reasons that come from the case and the state of the file, without reading its contents.
pub(crate) fn blockers(case: &Lifecycle, now: At, removed: bool, submitted: bool) -> Vec<Blocker> {
    let mut found = Vec::new();
    if case.access != Access::Restricted {
        found.push(Blocker::CaseOpen);
    }
    match case.retain_until {
        None => found.push(Blocker::NoDeadline),
        Some(until) if until > now => found.push(Blocker::NotDue),
        Some(_) => {}
    }
    if case.held().next().is_some() {
        found.push(Blocker::Held);
    }
    if removed {
        found.push(Blocker::Removed);
    }
    if !submitted {
        found.push(Blocker::NotSubmitted);
    }
    found
}

/// How much Traza keeps about a file.
struct Inventory {
    rows: i64,
    bytes: i64,
    extractions: i64,
    revisions: i64,
}

impl Inventory {
    fn of(tx: &Tx, id: &str) -> Result<Self> {
        let of = (tx.tenant()?, id);
        let text = tx.one(
            "SELECT count(*), coalesce(sum(length(cast(text AS BLOB))), 0) FROM document_content
             WHERE tenant_id = ? AND document_id = ?",
            of,
            |row| Ok((row.get(0)?, row.get(1)?)),
        )?;
        let (rows, bytes) = text.unwrap_or_default();
        Ok(Self {
            rows,
            bytes,
            extractions: tx.count(
                "SELECT count(*) FROM document_extraction_revision
                 WHERE tenant_id = ? AND document_id = ?",
                of,
            )?,
            revisions: tx.count(
                "SELECT count(*) FROM document_revision WHERE tenant_id = ? AND document_id = ?",
                of,
            )?,
        })
    }

    const fn bounded(&self) -> bool {
        self.rows <= MAX_ROWS
            && self.bytes <= MAX_TEXT
            && self.extractions <= MAX_REVISIONS
            && self.revisions <= MAX_REVISIONS
    }
}

/// Works out what removing a file would erase, and why it cannot be done yet if it cannot.
pub fn plan(tx: &Tx, id: &str) -> Result<Plan> {
    tx.require("case:lifecycle")?;
    let document: Document = chain::load(tx, id, None)?;
    let case = lifecycle::get(tx, &document.case_id)?;
    let holds = tx.count(
        "SELECT count(*) FROM lifecycle_hold
         WHERE tenant_id = ? AND case_id = ? AND released_at IS NULL",
        (tx.tenant()?, &*document.case_id),
    )?;
    let kept = Inventory::of(tx, id)?;
    let submission = handed_in(tx, &document)?;
    let removed = document.deletion.is_some();
    let mut blockers = blockers(&case, tx.now(), removed, submission.is_some());
    if !kept.bounded() {
        let place = blockers.iter().position(|found| *found == Blocker::NotSubmitted);
        blockers.insert(place.unwrap_or(blockers.len()), Blocker::TooMuch);
    }
    let (content, linkage) = if kept.bounded() {
        (Some(content_digest(tx, id)?), Some(linkage(tx, &document, submission.as_ref())?))
    } else {
        (None, None)
    };
    let plan = Plan {
        schema_version: "submitted-document-retention/1".into(),
        tenant_id: document.tenant_id,
        case_id: document.case_id,
        document_id: document.document_id,
        document_revision: document.revision,
        object_sha256: document.object.sha256,
        object_size_bytes: document.object.size_bytes,
        lifecycle_version: case.version,
        retain_until: case.retain_until,
        submission_id: submission.as_ref().map(|found| found.receipt_id.clone()),
        submission_sha256: submission.map(|found| found.sha256),
        content_rows: kept.rows,
        content_bytes: kept.bytes,
        extraction_revisions: kept.extractions,
        document_revisions: kept.revisions,
        active_holds: holds,
        content_inventory_sha256: content,
        linkage_sha256: linkage,
        eligible: blockers.is_empty(),
        blockers,
        sha256: document.sha256.clone(),
        document_sha256: document.sha256,
    };
    traza_cases::seal(&serde_json::to_value(plan)?)
}

/// The submission a file belongs to, after checking that both tell the same story.
fn handed_in(tx: &Tx, document: &Document) -> Result<Option<Submission>> {
    let Some(id) = &document.request_id else { return Ok(None) };
    let request = request::load(tx, id, None)?;
    let Some(found) = Submission::of(tx, id)? else { return Ok(None) };
    let mut listed = found.documents.iter().filter(|item| item.document_id == document.document_id);
    let (item, again) = (listed.next(), listed.next());
    let same = item.is_some_and(|item| {
        item.object_sha256 == document.object.sha256
            && item.size_bytes == document.object.size_bytes
            && item.media_type == document.media_type
            && Some(&item.requirement_key) == document.requirement_key.as_ref()
    });
    let bound = request.status == request::Status::Submitted
        && request.receipt_id.as_ref() == Some(&found.receipt_id)
        && request.submission_sha256.as_ref() == Some(&found.sha256)
        && request.case_id == document.case_id
        && found.case_id == document.case_id;
    if same && bound && again.is_none() { Ok(Some(found)) } else { Err(damaged()) }
}

/// Digest of every name, page, quote and value kept about a file.
fn content_digest(tx: &Tx, id: &str) -> Result<Digest> {
    let rows = tx.all(
        "SELECT kind, item_key, text, text_sha256 FROM document_content
         WHERE tenant_id = ? AND document_id = ? ORDER BY kind, item_key",
        (tx.tenant()?, id),
        |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, String>(2)?,
                row.get::<_, String>(3)?,
            ))
        },
    )?;
    let mut lines = String::new();
    for row in rows {
        if digest(&row.2) != row.3 {
            return Err(damaged());
        }
        lines.push_str(&canonical(&row));
        lines.push('\n');
    }
    named(&lines)
}

/// Digest of everything that points to a file: its versions, the values and the submission.
fn linkage(tx: &Tx, document: &Document, submission: Option<&Submission>) -> Result<Digest> {
    let id = document.document_id.as_str();
    let mut lines = String::new();
    let mut add = |kind: &str, row: serde_json::Value| {
        lines.push_str(&canonical(&(kind, row)));
        lines.push('\n');
    };
    let revisions: Vec<i64> = tx.values(
        "SELECT revision FROM document_revision WHERE tenant_id = ? AND document_id = ?
         ORDER BY revision",
        (tx.tenant()?, id),
    )?;
    for number in revisions {
        let version: Document = chain::load(tx, id, Some(number))?;
        if version.case_id != document.case_id || version.object != document.object {
            return Err(damaged());
        }
        add("document", serde_json::json!([number, version.case_id, version.sha256]));
    }
    let values = tx.all(
        "SELECT extraction_id, revision FROM document_extraction_revision
         WHERE tenant_id = ? AND document_id = ? ORDER BY extraction_id, revision",
        (tx.tenant()?, id),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, i64>(1)?)),
    )?;
    for (value, number) in values {
        let version: Extraction = chain::load(tx, &value, Some(number))?;
        if version.case_id != document.case_id {
            return Err(damaged());
        }
        add("extraction", serde_json::json!([value, number, version.case_id, version.sha256]));
    }
    let linked = tx.all(
        "SELECT DISTINCT s.receipt_id, s.case_id, s.sha256
         FROM kyb_submission s, json_each(s.payload_json, '$.documents') d
         WHERE s.tenant_id = ? AND d.value ->> '$.document_id' = ? LIMIT 2",
        (tx.tenant()?, id),
        |row| Ok([row.get::<_, String>(0)?, row.get(1)?, row.get(2)?]),
    )?;
    let expected: Vec<_> = submission
        .iter()
        .map(|found| {
            [found.receipt_id.to_string(), document.case_id.to_string(), found.sha256.to_string()]
        })
        .collect();
    if linked != expected {
        return Err(damaged());
    }
    lines.push_str(&canonical(&("submission", expected)));
    named(&lines)
}

fn named(lines: &str) -> Result<Digest> {
    Digest::new(sha256(lines.as_bytes())).map_err(Error::internal)
}

/// Erases a file that was handed in, exactly as planned, and leaves the receipt of the removal.
pub(crate) fn retire(tx: &Tx, id: &str, body: &Retire, key: &Key) -> Result<DocumentView> {
    tx.require("case:lifecycle")?;
    let request = request_hash(&format!("document.retention:{id}"), body);
    if let Some(done) = receipt::find(tx, key.as_str(), &request)? {
        return metadata(tx, id, Some(done.revision));
    }
    if *body.confirm_document_id != *id {
        return Err(Error::conflict(
            "DOCUMENT_RETENTION_CONFIRMATION",
            "Confirma exactamente el documento que quieres eliminar.",
        ));
    }
    let plan = plan(tx, id)?;
    if plan.document_revision != body.expected_revision || plan.sha256 != body.plan_sha256 {
        return Err(Error::conflict(
            "DOCUMENT_RETENTION_PLAN_CHANGED",
            "Algo cambió desde que viste el plan. Revísalo de nuevo antes de eliminar.",
        ));
    }
    if let Some(blocker) = plan.blockers.first() {
        return Err(Error::conflict("DOCUMENT_RETENTION_BLOCKED", blocker.label())
            .with("blockers", serde_json::to_value(&plan.blockers)?));
    }
    // The database overwrites what it erases, instead of only forgetting where it was.
    tx.value::<i64>("PRAGMA secure_delete = ON", [])?;
    if tx.value::<i64>("PRAGMA secure_delete", [])? != Some(1) {
        return Err(damaged());
    }
    let prior: Document = chain::load(tx, id, None)?;
    let binding = binding(&plan).ok_or_else(damaged)?;
    let saved = intake::withdraw(tx, &prior, body.reason.clone(), Some(binding))?;
    let erased = saved.deletion.as_ref().map(|deletion| deletion.content_rows_removed);
    if erased != Some(plan.content_rows) {
        return Err(damaged());
    }
    let left = (Resource::Document, id, saved.revision);
    receipt::keep(tx, key, &request, "document.retention", left)?;
    tx.audit(
        event("document.retention_requested", "case:lifecycle", &saved)
            .meta("plan_sha256", &plan.sha256)
            .meta("submission_sha256", &plan.submission_sha256)
            .meta("content_rows_removed", plan.content_rows)
            .meta("content_bytes_removed", plan.content_bytes)
            .meta("object_deleted", false),
    )?;
    metadata(tx, id, Some(saved.revision))
}

/// The parts of a plan that stay with the file for good. A plan without blockers has them all.
fn binding(plan: &Plan) -> Option<RetentionBinding> {
    Some(RetentionBinding {
        plan_sha256: plan.sha256.clone(),
        document_revision: plan.document_revision,
        document_sha256: plan.document_sha256.clone(),
        lifecycle_version: plan.lifecycle_version,
        retain_until: plan.retain_until?,
        submission_id: plan.submission_id.clone()?,
        submission_sha256: plan.submission_sha256.clone()?,
        content_inventory_sha256: plan.content_inventory_sha256.clone()?,
        linkage_sha256: plan.linkage_sha256.clone()?,
        content_bytes_removed: plan.content_bytes,
        extraction_revisions_retained: plan.extraction_revisions,
    })
}
