//! The case folder: its title, notes and subjects.

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_db::{Event, Key, Tx};
use traza_kit::{
    At, Error, Identifier, Page, Result, Str, canonical, choice, cursor_decode, digest, unchecked,
};

use crate::drafts;

choice! {
    pub enum CaseStatus {
        Open = "open" => "Abierto",
        OnHold = "on_hold" => "En pausa",
        Closed = "closed" => "Cerrado",
    }
}

choice! {
    pub enum Classification {
        Standard = "standard" => "Normal",
        Sensitive = "sensitive" => "Reservado",
    }
}

choice! {
    pub enum ProofKind {
        Revision = "source_revision" => "Versión de una fuente",
        Manifest = "source_manifest" => "Registro de una fuente",
        Query = "query_execution" => "Consulta",
        Metric = "metric_observation" => "Indicador",
        Document = "document_chunk" => "Documento",
        Review = "review_decision" => "Revisión",
        Report = "report_artifact" => "Informe",
    }
}

/// A pointer from a note to what supports it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Proof {
    pub evidence_id: Str<1, 500>,
    pub evidence_type: ProofKind,
    pub object_id: String,
    #[serde(default)]
    pub source_revision_id: Option<Str<1, 500>>,
    pub label: String,
    pub access_class: String,
    #[serde(default)]
    pub as_of: Option<At>,
    #[serde(default)]
    pub uri: Option<String>,
}

fn standard() -> Classification {
    Classification::Standard
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CreateCase {
    pub title: Str<1, 300>,
    #[serde(default)]
    pub description: Option<Str<0, 10000>>,
    pub purpose_code: String,
    #[serde(default = "standard")]
    pub classification: Classification,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AddNote {
    pub body: Str<1, 50000>,
    #[serde(default)]
    pub evidence: Vec<Proof>,
}
unchecked!(CreateCase, AddNote);

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CaseNote {
    pub note_id: String,
    pub case_id: String,
    pub tenant_id: String,
    pub body: String,
    pub evidence: Vec<Proof>,
    pub author_id: String,
    pub supersedes_note_id: Option<String>,
    pub created_at: At,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Subject {
    pub case_subject_id: String,
    pub case_id: String,
    /// `entity`, `asset`, `geography` or `free_text`.
    pub subject_type: String,
    pub subject_id: Option<String>,
    pub label: String,
    pub reason: Option<String>,
    pub added_by: String,
    pub added_at: At,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CaseSummary {
    pub case_id: Identifier,
    pub tenant_id: String,
    pub title: String,
    pub status: CaseStatus,
    pub classification: Classification,
    pub subject_count: i64,
    pub updated_at: At,
    pub version: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Folder {
    #[serde(flatten)]
    pub summary: CaseSummary,
    pub description: Option<String>,
    pub purpose_code: String,
    pub created_by: String,
    pub created_at: At,
    pub subjects: Vec<Subject>,
    pub recent_notes: Vec<CaseNote>,
}

/// Rows of `c` a person may open: not quarantined, restricted or past their retention.
pub const VISIBLE: &str = "NOT EXISTS (SELECT 1 FROM cases_active_quarantine q
        WHERE q.tenant_id = c.tenant_id AND q.case_id = c.case_id)
    AND EXISTS (SELECT 1 FROM identity_tenant t
        WHERE t.tenant_id = c.tenant_id AND t.status = 'active')
    AND NOT EXISTS (SELECT 1 FROM lifecycle_case l
        WHERE l.tenant_id = c.tenant_id AND l.case_id = c.case_id AND (l.access = 'restricted'
            OR cpdi_utc_deadline(l.retain_until) <= strftime('%Y-%m-%dT%H:%M:%fZ', 'now')))";

fn missing() -> Error {
    Error::missing("CASE_NOT_FOUND", "Ese caso no existe o no tienes acceso.")
}

/// Fails unless the case exists in this workspace and can be opened. Returns its version.
pub fn visible(tx: &Tx, case: &str) -> Result<i64> {
    tx.value(
        &format!(
            "SELECT c.version FROM cases_case c WHERE c.tenant_id = ? AND c.case_id = ? AND {VISIBLE}"
        ),
        (tx.tenant()?, case),
    )?
    .ok_or_else(missing)
}

fn key_hash(key: &Key, namespace: Option<&str>) -> String {
    match namespace {
        Some(name) => digest(&json!({"namespace": name, "key": key.as_str()})),
        None => digest(&key.as_str()),
    }
}

fn reused() -> Error {
    Error::conflict("IDEMPOTENCY_CONFLICT", "Esa clave ya se usó para una solicitud distinta.")
}

/// Creates a folder once per key. `namespace` keeps commands that share a key apart.
pub fn create(tx: &Tx, body: &CreateCase, key: &Key, namespace: Option<&str>) -> Result<Folder> {
    tx.require("case:create")?;
    let (tenant, hash, request) = (tx.tenant()?, key_hash(key, namespace), digest(body));
    let existing: Option<(String, String)> = tx.one(
        "SELECT case_id, request_hash FROM cases_case
         WHERE tenant_id = ? AND idempotency_key_hash = ?",
        (tenant, &hash),
        |row| Ok((row.get(0)?, row.get(1)?)),
    )?;
    if let Some((case, stored)) = existing {
        visible(tx, &case)?;
        return if stored == request { open(tx, &case) } else { Err(reused()) };
    }
    let case = tx.id("case");
    let payload = json!({
        "case_id": case,
        "tenant_id": tenant,
        "title": body.title,
        "status": CaseStatus::Open,
        "classification": body.classification,
        "subject_count": 0,
        "updated_at": tx.now(),
        "version": 0,
        "description": body.description,
        "purpose_code": body.purpose_code,
        "created_by": tx.principal_id()?,
        "created_at": tx.now(),
        "subjects": [],
        "recent_notes": [],
    });
    tx.run(
        "INSERT INTO cases_case (case_id, tenant_id, title, status, classification, version,
            updated_at, payload_json, idempotency_key_hash, request_hash)
         VALUES (?, ?, ?, 'open', ?, 0, ?, ?, ?, ?)",
        (
            &case,
            tenant,
            &*body.title,
            body.classification,
            tx.now(),
            canonical(&payload),
            hash,
            request,
        ),
    )?;
    tx.audit(Event::new("case.created", "case:create", "case", &case).reason(&body.purpose_code))?;
    open(tx, &case)
}

/// The folder with its subjects and its fifty newest notes.
pub fn open(tx: &Tx, case: &str) -> Result<Folder> {
    tx.require("case:read")?;
    visible(tx, case)?;
    let tenant = tx.tenant()?;
    let payload: Value = tx
        .doc(
            "SELECT payload_json FROM cases_case WHERE tenant_id = ? AND case_id = ?",
            (tenant, case),
        )?
        .ok_or_else(missing)?;
    let mut folder: Folder = serde_json::from_value(payload)?;
    folder.subjects = tx.docs(
        "SELECT payload_json FROM cases_case_subject WHERE tenant_id = ? AND case_id = ?
         ORDER BY added_at, case_subject_id",
        (tenant, case),
    )?;
    folder.recent_notes = tx.docs(
        "SELECT payload_json FROM cases_case_note WHERE tenant_id = ? AND case_id = ?
         ORDER BY created_at DESC, note_id DESC LIMIT 50",
        (tenant, case),
    )?;
    folder.summary.subject_count = folder.subjects.len() as i64;
    Ok(folder)
}

/// Rewrites the header and moves its version forward.
fn touch(tx: &Tx, case: &str, change: impl FnOnce(&mut Value)) -> Result<()> {
    let tenant = tx.tenant()?;
    let mut payload: Value = tx
        .doc(
            "SELECT payload_json FROM cases_case WHERE tenant_id = ? AND case_id = ?",
            (tenant, case),
        )?
        .ok_or_else(missing)?;
    let version = payload["version"].as_i64().unwrap_or(0) + 1;
    payload["version"] = json!(version);
    payload["updated_at"] = json!(tx.now());
    change(&mut payload);
    tx.run(
        "UPDATE cases_case SET title = ?, status = ?, version = ?, updated_at = ?, payload_json = ?
         WHERE tenant_id = ? AND case_id = ?",
        (
            payload["title"].as_str(),
            payload["status"].as_str(),
            version,
            tx.now(),
            canonical(&payload),
            tenant,
            case,
        ),
    )?;
    Ok(())
}

pub(crate) fn retitle(tx: &Tx, case: &str, title: &str) -> Result<()> {
    touch(tx, case, |payload| payload["title"] = json!(title))
}

pub fn set_status(tx: &Tx, case: &str, status: CaseStatus) -> Result<()> {
    tx.require("case:write")?;
    visible(tx, case)?;
    touch(tx, case, |payload| payload["status"] = json!(status))?;
    tx.audit(Event::new("case.status.changed", "case:write", "case", case).meta("status", status))?;
    Ok(())
}

pub fn add_note(
    tx: &Tx,
    case: &str,
    body: &AddNote,
    key: &Key,
    namespace: Option<&str>,
) -> Result<CaseNote> {
    tx.require("case:write")?;
    visible(tx, case)?;
    let tenant = tx.tenant()?;
    let hash = key_hash(key, namespace);
    let request = digest(&json!({"case_id": case, "request": body}));
    let existing: Option<(String, String)> = tx.one(
        "SELECT request_hash, payload_json FROM cases_case_note
         WHERE tenant_id = ? AND idempotency_key_hash = ?",
        (tenant, &hash),
        |row| Ok((row.get(0)?, row.get(1)?)),
    )?;
    if let Some((stored, payload)) = existing {
        return if stored == request { Ok(serde_json::from_str(&payload)?) } else { Err(reused()) };
    }
    let note = CaseNote {
        note_id: tx.id("note"),
        case_id: case.into(),
        tenant_id: tenant.into(),
        body: body.body.to_string(),
        evidence: body.evidence.clone(),
        author_id: tx.principal_id()?.into(),
        supersedes_note_id: None,
        created_at: tx.now(),
    };
    tx.run(
        "INSERT INTO cases_case_note (note_id, case_id, tenant_id, author_id, supersedes_note_id,
            created_at, payload_json, idempotency_key_hash, request_hash)
         VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?)",
        (&note.note_id, case, tenant, &note.author_id, tx.now(), canonical(&note), hash, request),
    )?;
    touch(tx, case, |_| {})?;
    tx.audit(
        Event::new("case.note.added", "case:write", "case", case).meta("note_id", &note.note_id),
    )?;
    drafts::settle(tx, key)?;
    Ok(note)
}

pub(crate) fn add_subject(
    tx: &Tx,
    case: &str,
    id: &str,
    label: &str,
    reason: &str,
) -> Result<Subject> {
    tx.require("case:write")?;
    let subject = Subject {
        case_subject_id: tx.id("subject"),
        case_id: case.into(),
        subject_type: "free_text".into(),
        subject_id: Some(id.into()),
        label: label.chars().take(500).collect(),
        reason: Some(reason.into()),
        added_by: tx.principal_id()?.into(),
        added_at: tx.now(),
    };
    tx.run(
        "INSERT INTO cases_case_subject VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            &subject.case_subject_id,
            case,
            tx.tenant()?,
            &subject.subject_type,
            id,
            &subject.label,
            tx.now(),
            canonical(&subject),
        ),
    )?;
    touch(tx, case, |_| {})?;
    Ok(subject)
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CaseFilters {
    #[serde(default)]
    pub statuses: Vec<CaseStatus>,
    #[serde(default)]
    pub subject_type: Option<String>,
    #[serde(default)]
    pub query: Option<String>,
}

pub fn list(
    tx: &Tx,
    filters: &CaseFilters,
    cursor: Option<&str>,
    limit: usize,
) -> Result<Page<CaseSummary>> {
    tx.require("case:read")?;
    let tenant = tx.tenant()?;
    let scope = format!("cases:{tenant}:{}", &digest(filters)[..16]);
    let anchor = cursor_decode(cursor, &scope)?.unwrap_or_default();
    let (before, last) = (anchor.first(), anchor.get(1));
    let statuses = (!filters.statuses.is_empty()).then(|| canonical(&filters.statuses));
    let rows = tx.all(
        &format!(
            "SELECT c.payload_json, c.updated_at, c.case_id,
                (SELECT count(*) FROM cases_case_subject s
                    WHERE s.tenant_id = c.tenant_id AND s.case_id = c.case_id)
             FROM cases_case c WHERE c.tenant_id = ?1 AND {VISIBLE}
               AND (?2 IS NULL OR c.status IN (SELECT value FROM json_each(?2)))
               AND (?3 IS NULL OR EXISTS (SELECT 1 FROM cases_case_subject s
                    WHERE s.tenant_id = c.tenant_id AND s.case_id = c.case_id AND s.subject_type = ?3))
               AND (?4 IS NULL OR instr(fold(c.title), fold(?4)) > 0)
               AND (?5 IS NULL OR (c.updated_at, c.case_id) < (?5, ?6))
             ORDER BY c.updated_at DESC, c.case_id DESC LIMIT ?7"
        ),
        (tenant, statuses, &filters.subject_type, &filters.query, before, last, limit as i64 + 1),
        |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, String>(2)?,
                row.get::<_, i64>(3)?,
            ))
        },
    )?;
    let page = Page::from_rows(rows, limit, &scope, |row| vec![row.1.clone(), row.2.clone()]);
    let next_cursor = page.next_cursor;
    let items = page
        .items
        .into_iter()
        .map(|(payload, _, _, subjects)| {
            let mut summary: CaseSummary = serde_json::from_str(&payload)?;
            summary.subject_count = subjects;
            Ok(summary)
        })
        .collect::<Result<_>>()?;
    Ok(Page { items, next_cursor })
}
