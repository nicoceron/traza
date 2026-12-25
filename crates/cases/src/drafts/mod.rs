//! What someone was writing and has not saved yet.
//!
//! Each person has at most one draft for each thing they can write: an open case, or one they
//! are about to open. Only that person reads it, not even an administrator can. It is deleted
//! seven days after its last change, and its receipts keep digests, never text.

pub mod forms;
mod target;

use chrono::TimeDelta;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use traza_db::{Event, Key, Tx, sealed};
use traza_kit::{At, Digest, Error, Page, Result, canon, canonical, choice, cursor_decode, digest};

use crate::{folder, offboard};

pub use forms::settle;
pub use target::{Discard, Save, Shape, Target, TargetKind};

const DAYS: i64 = 7;
const PER_PERSON: i64 = 50;
/// Expired drafts deleted along with each new version, so none waits for the hourly job.
const SWEEP: i64 = 50;

/// A draft as it is stored.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Record {
    pub schema_version: String,
    pub draft_id: String,
    pub tenant_id: String,
    pub principal_id: String,
    pub target: Target,
    pub version: i64,
    pub base_revision: Option<i64>,
    pub payload: Map<String, Value>,
    pub payload_sha256: Digest,
    pub previous_sha256: Option<Digest>,
    pub updated_at: At,
    pub expires_at: At,
    pub sha256: Digest,
}

/// A draft without its text.
#[derive(Debug, Clone, Serialize)]
pub struct Summary {
    pub draft_id: String,
    pub target: Target,
    pub label: String,
    pub version: i64,
    pub base_revision: Option<i64>,
    pub payload_sha256: Digest,
    pub sha256: Digest,
    pub updated_at: At,
    pub expires_at: At,
}

choice! {
    pub enum Action { Save = "save" => "Guardar", Discard = "discard" => "Descartar" }
}

/// Proof that a command ran. It outlives the text and never contains it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Receipt {
    pub schema_version: String,
    pub draft_id: String,
    pub target: Target,
    pub action: Action,
    pub version: i64,
    pub base_revision: Option<i64>,
    pub payload_sha256: Digest,
    pub sha256: Digest,
    pub recorded_at: At,
    pub expires_at: Option<At>,
}

impl Record {
    /// The title the person gave it, if any.
    pub fn label(&self) -> &str {
        self.payload.get("title").and_then(Value::as_str).unwrap_or_default()
    }

    fn summary(self) -> Summary {
        Summary {
            label: self.label().to_owned(),
            draft_id: self.draft_id,
            target: self.target,
            version: self.version,
            base_revision: self.base_revision,
            payload_sha256: self.payload_sha256,
            sha256: self.sha256,
            updated_at: self.updated_at,
            expires_at: self.expires_at,
        }
    }

    /// What the columns of its row must say.
    fn columns(&self) -> String {
        json!([
            self.tenant_id,
            self.principal_id,
            self.draft_id,
            self.target.kind,
            self.target.form,
            self.target.case_id,
            self.base_revision,
            self.version,
            self.payload_sha256,
            self.sha256,
            self.updated_at,
            self.expires_at,
        ])
        .to_string()
    }
}

/// The columns of a row `d`, written as [`Record::columns`] writes them.
const COLUMNS: &str = "json_array(d.tenant_id, d.principal_id, d.draft_id, d.target_kind, d.form,
    d.case_id, d.base_revision, d.version, d.payload_sha256, d.sha256, d.updated_at, d.expires_at)";

fn missing() -> Error {
    Error::missing("DRAFT_NOT_FOUND", "Ese texto sin guardar ya no existe.")
}

fn changed(actual: i64) -> Error {
    Error::conflict(
        "DRAFT_VERSION_CONFLICT",
        "Este borrador cambió en otra ventana. Ábrelo de nuevo para ver lo último.",
    )
    .with("actual_version", actual)
}

/// A closed workspace hides its drafts with everything else.
fn enter(tx: &Tx, permission: &str) -> Result<()> {
    tx.require(permission)?;
    if offboard::closed(tx)? { Err(missing()) } else { Ok(()) }
}

fn read(stored: &str, columns: &str) -> Result<Record> {
    serde_json::from_str::<Record>(stored)
        .ok()
        .filter(|record| {
            canon::verify_sealed(stored, "sha256", &record.sha256).is_ok()
                && digest(&record.payload) == *record.payload_sha256
                && record.target.draft_id() == record.draft_id
                && record.columns() == columns
        })
        .ok_or_else(|| {
            Error::integrity(
                "DRAFT_INTEGRITY_INVALID",
                "El borrador guardado está dañado y no se puede leer.",
            )
        })
}

fn current(tx: &Tx, id: &str) -> Result<Option<Record>> {
    let row = tx.one(
        &format!(
            "SELECT d.payload_json, {COLUMNS} FROM workspace_draft d
             WHERE d.tenant_id = ? AND d.principal_id = ? AND d.draft_id = ?
               AND cpdi_utc_deadline(d.expires_at) > cpdi_utc_deadline(?)"
        ),
        (tx.tenant()?, tx.principal_id()?, id, tx.now()),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
    )?;
    row.map(|(stored, columns)| read(&stored, &columns)).transpose()
}

/// One draft of the person asking.
pub fn get(tx: &Tx, id: &str) -> Result<Record> {
    enter(tx, "case:read")?;
    let record = current(tx, id)?.ok_or_else(missing)?;
    if let Some(case) = &record.target.case_id {
        folder::visible(tx, case)?;
    }
    Ok(record)
}

/// The drafts of the person asking, newest first, without those of cases they cannot open.
pub fn list(tx: &Tx, cursor: Option<&str>, limit: usize) -> Result<Page<Summary>> {
    Ok(records(tx, cursor, limit)?.map(Record::summary))
}

/// Drafts `d` a person can read at a moment, without those of cases they cannot open.
fn readable() -> String {
    format!(
        "d.tenant_id = ?1 AND d.principal_id = ?2
         AND cpdi_utc_deadline(d.expires_at) > cpdi_utc_deadline(?3)
         AND (d.case_id IS NULL OR EXISTS (SELECT 1 FROM cases_case c
              WHERE c.tenant_id = d.tenant_id AND c.case_id = d.case_id AND {}))",
        folder::VISIBLE
    )
}

/// Whether the person asking has something to go back to.
pub(crate) fn waiting(tx: &Tx) -> Result<bool> {
    enter(tx, "case:read")?;
    let sql = format!("SELECT 1 FROM workspace_draft d WHERE {}", readable());
    tx.exists(&sql, (tx.tenant()?, tx.principal_id()?, tx.now()))
}

pub(crate) fn records(tx: &Tx, cursor: Option<&str>, limit: usize) -> Result<Page<Record>> {
    enter(tx, "case:read")?;
    let (tenant, person) = (tx.tenant()?, tx.principal_id()?);
    let scope = format!("drafts:{tenant}:{person}");
    let anchor = cursor_decode(cursor, &scope)?.unwrap_or_default();
    let rows = tx.all(
        &format!(
            "SELECT d.payload_json, {COLUMNS}, cpdi_utc_deadline(d.updated_at) AS moment, d.draft_id
             FROM workspace_draft d WHERE {}
               AND (?4 IS NULL OR moment < ?4 OR (moment = ?4 AND d.draft_id > ?5))
             ORDER BY moment DESC, d.draft_id LIMIT ?6",
            readable()
        ),
        (tenant, person, tx.now(), anchor.first(), anchor.get(1), limit as i64 + 1),
        |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, String>(2)?,
                row.get::<_, String>(3)?,
            ))
        },
    )?;
    let page = Page::from_rows(rows, limit, &scope, |row| vec![row.2.clone(), row.3.clone()]);
    let items = page.items.iter().map(|(stored, columns, ..)| read(stored, columns));
    Ok(Page { items: items.collect::<Result<_>>()?, next_cursor: page.next_cursor })
}

/// The receipt of a command that already ran.
pub fn operation(tx: &Tx, key: &str, request: &str) -> Result<Receipt> {
    enter(tx, "case:read")?;
    replay(tx, key, request)?.ok_or_else(|| {
        Error::missing("DRAFT_OPERATION_NOT_FOUND", "Esa solicitud todavía no se ha guardado.")
    })
}

fn replay(tx: &Tx, key: &str, request: &str) -> Result<Option<Receipt>> {
    let row = tx.one(
        "SELECT principal_id, request_sha256, receipt_json FROM workspace_draft_operation
         WHERE tenant_id = ? AND key_hash = ?",
        (tx.tenant()?, digest(&key)),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?, row.get::<_, String>(2)?)),
    )?;
    let Some((person, stored, receipt)) = row else { return Ok(None) };
    if person != tx.principal_id()? || stored != request {
        return Err(Error::conflict(
            "DRAFT_OPERATION_MISMATCH",
            "Esa clave ya se usó para otro borrador.",
        ));
    }
    Ok(Some(serde_json::from_str(&receipt)?))
}

fn request(action: Action, id: &str, body: &impl Serialize) -> String {
    digest(&json!({"action": action, "draft_id": id, "body": body}))
}

/// Keeps the next version of a draft. `expected_version` is zero for a new one.
pub fn save(tx: &Tx, id: &str, body: Save, key: &Key) -> Result<Receipt> {
    enter(tx, "case:write")?;
    let request = request(Action::Save, id, &body);
    if let Some(done) = replay(tx, key.as_str(), &request)? {
        return Ok(done);
    }
    if id != body.target.draft_id() {
        return Err(Error::invalid(
            "DRAFT_ID_MISMATCH",
            "El identificador no corresponde a lo que se está escribiendo.",
        ));
    }
    let prior = current(tx, id)?;
    let actual = prior.as_ref().map_or(0, |prior| prior.version);
    starting_point(tx, &body)?;
    if actual != body.expected_version {
        return Err(changed(actual));
    }
    let record = store(tx, prior.as_ref(), body)?;
    receipt(tx, Action::Save, &record, key, &request)
}

/// Deletes a draft for good.
pub fn discard(tx: &Tx, id: &str, body: &Discard, key: &Key) -> Result<Receipt> {
    enter(tx, "case:write")?;
    let request = request(Action::Discard, id, body);
    if let Some(done) = replay(tx, key.as_str(), &request)? {
        return Ok(done);
    }
    let record = current(tx, id)?.ok_or_else(missing)?;
    if record.version != body.expected_version {
        return Err(changed(record.version));
    }
    remove(tx, &record)?;
    receipt(tx, Action::Discard, &record, key, &request)
}

/// A draft of a case starts from a version that exists, in a case the person can open.
fn starting_point(tx: &Tx, body: &Save) -> Result<()> {
    let Some(case) = &body.target.case_id else { return Ok(()) };
    folder::visible(tx, case)?;
    let newest = newest(tx, case)?;
    if body.base_revision.is_some_and(|base| base <= newest) {
        return Ok(());
    }
    Err(Error::invalid(
        "DRAFT_BASE_REVISION_INVALID",
        "El borrador debe partir de una versión guardada del caso.",
    ))
}

/// The number of the newest version of a case.
fn newest(tx: &Tx, case: &str) -> Result<i64> {
    let sql = "SELECT max(revision) FROM work_revision WHERE tenant_id = ? AND case_id = ?";
    tx.value::<Option<i64>>(sql, (tx.tenant()?, case))?.flatten().ok_or_else(|| {
        Error::missing("WORK_NOT_FOUND", "Este caso todavía no tiene un trabajo guardado.")
    })
}

/// Writes the next version of a draft.
fn store(tx: &Tx, prior: Option<&Record>, body: Save) -> Result<Record> {
    let (tenant, person, now) = (tx.tenant()?, tx.principal_id()?, tx.now());
    tx.run(
        "DELETE FROM workspace_draft WHERE rowid IN (SELECT rowid FROM workspace_draft
            WHERE tenant_id = ? AND cpdi_utc_deadline(expires_at) <= cpdi_utc_deadline(?) LIMIT ?)",
        (tenant, now, SWEEP),
    )?;
    let count = "SELECT count(*) FROM workspace_draft WHERE tenant_id = ? AND principal_id = ?";
    if prior.is_none() && tx.count(count, (tenant, person))? >= PER_PERSON {
        return Err(Error::conflict(
            "DRAFT_LIMIT_REACHED",
            "Ya tienes 50 borradores. Descarta uno para que este también se guarde.",
        ));
    }
    let (stored, _) = sealed(
        &json!({
            "schema_version": "workspace-draft/1",
            "draft_id": body.target.draft_id(),
            "tenant_id": tenant,
            "principal_id": person,
            "target": body.target,
            "version": prior.map_or(1, |prior| prior.version + 1),
            "base_revision": body.base_revision,
            "payload_sha256": digest(&body.payload),
            "payload": body.payload,
            "previous_sha256": prior.map(|prior| &prior.sha256),
            "updated_at": now,
            "expires_at": now + TimeDelta::days(DAYS),
        }),
        "sha256",
    )?;
    let record: Record = serde_json::from_str(&stored)?;
    tx.run(
        "INSERT INTO workspace_draft VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
         ON CONFLICT(tenant_id, principal_id, draft_id) DO UPDATE SET
            base_revision = excluded.base_revision, version = excluded.version,
            payload_sha256 = excluded.payload_sha256, sha256 = excluded.sha256,
            updated_at = excluded.updated_at, expires_at = excluded.expires_at,
            payload_json = excluded.payload_json",
        (
            tenant,
            person,
            &record.draft_id,
            record.target.kind,
            record.target.form,
            record.target.case_id.as_deref(),
            record.base_revision,
            record.version,
            record.payload_sha256.as_str(),
            record.sha256.as_str(),
            // The row repeats the exact text of the record, which omits an empty fraction.
            record.updated_at.to_string(),
            record.expires_at.to_string(),
            stored,
        ),
    )?;
    remember(tx, "saved", &record)?;
    Ok(record)
}

fn remove(tx: &Tx, record: &Record) -> Result<()> {
    tx.run(
        "DELETE FROM workspace_draft WHERE tenant_id = ? AND principal_id = ? AND draft_id = ?",
        (tx.tenant()?, tx.principal_id()?, &record.draft_id),
    )?;
    remember(tx, "discarded", record)
}

fn remember(tx: &Tx, what: &str, record: &Record) -> Result<()> {
    let target = &record.target;
    let (kind, id) = match &target.case_id {
        Some(case) => ("case", case.as_str()),
        None => ("workspace_draft", record.draft_id.as_str()),
    };
    let event = Event::new(&format!("workspace_draft.{what}"), "case:write", kind, id)
        .reason("recoverable_private_draft")
        .meta("draft_id", &record.draft_id)
        .meta("version", record.version)
        .meta("sha256", &record.sha256)
        .meta("target_kind", target.kind)
        .meta("form", target.form);
    tx.audit(event).map(|_| ())
}

fn receipt(tx: &Tx, action: Action, record: &Record, key: &Key, request: &str) -> Result<Receipt> {
    let receipt = Receipt {
        schema_version: "workspace-draft-receipt/1".into(),
        draft_id: record.draft_id.clone(),
        target: record.target.clone(),
        action,
        version: record.version,
        base_revision: record.base_revision,
        payload_sha256: record.payload_sha256.clone(),
        sha256: record.sha256.clone(),
        recorded_at: tx.now(),
        expires_at: (action == Action::Save).then_some(record.expires_at),
    };
    tx.run(
        "INSERT INTO workspace_draft_operation VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            tx.tenant()?,
            digest(&key.as_str()),
            tx.principal_id()?,
            request,
            action,
            &receipt.draft_id,
            canonical(&receipt),
        ),
    )?;
    Ok(receipt)
}

/// Deletes expired drafts and those of closed workspaces. Says whether there may be more.
pub(crate) fn purge(tx: &Tx, limit: i64) -> Result<bool> {
    tx.require("internal:draft_purge")?;
    let gone = tx.run(
        "DELETE FROM workspace_draft WHERE rowid IN (SELECT d.rowid FROM workspace_draft d
            WHERE cpdi_utc_deadline(d.expires_at) <= cpdi_utc_deadline(?1)
               OR NOT EXISTS (SELECT 1 FROM identity_tenant t
                    WHERE t.tenant_id = d.tenant_id AND t.status = 'active') LIMIT ?2)",
        (tx.now(), limit),
    )?;
    Ok(gone as i64 == limit)
}
