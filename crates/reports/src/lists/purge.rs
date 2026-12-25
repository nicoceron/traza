//! Erasing the entries of a retired list once its term ends. Digests, versions and what each
//! case kept stay; what the entries said goes.

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest as _, Sha256};
use traza_cases::{request_hash, seal};
use traza_db::{Event, Key, Tx};
use traza_kit::{
    At, Check, Digest, Error, Identifier, Result, Rule, canonical, choice, digest, rule,
    rusqlite::types::ValueRef,
};

use super::{
    model::ListStatus,
    store::{self, PURGED, card, scope},
    writing::MANAGE,
};

const MAX_ENTRIES: i64 = 20_000;
const MAX_KEYS: i64 = 100_000;
const MAX_USES: i64 = 100_000;
const MAX_BYTES: i64 = 32 * 1024 * 1024;

choice! {
    /// What still keeps the entries.
    pub enum Blocker {
        NotRetired = "LIST_NOT_RETIRED" => "La lista sigue en uso. Primero retírala.",
        NotDue = "RETENTION_NOT_DUE" => "Todavía no termina el plazo para conservarla.",
        Held = "ACTIVE_CASE_HOLD" => "Un caso comparado con esta lista tiene una orden de conservación.",
        TooLarge = "INVENTORY_LIMIT" => "La lista es demasiado grande para borrarla en un solo paso.",
        Purged = "ALREADY_PURGED" => "Las entradas ya se borraron.",
    }
}

/// Exactly what would be erased. Confirming quotes its digest, so nothing else can go.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PurgePlan {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub list_id: Identifier,
    pub list_revision: i64,
    pub list_sha256: Digest,
    pub content_version: i64,
    pub evaluated_on: NaiveDate,
    pub retain_until: NaiveDate,
    pub entry_revisions: i64,
    pub match_keys: i64,
    pub entry_payload_bytes: i64,
    pub linked_cases: i64,
    pub case_uses: i64,
    pub active_holds: i64,
    pub inventory_sha256: Option<Digest>,
    pub eligible: bool,
    pub blockers: Vec<Blocker>,
    pub prior_receipt_sha256: Option<Digest>,
    pub sha256: Digest,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Purge {
    pub expected_revision: i64,
    pub confirm_list_id: Identifier,
    pub plan_sha256: Digest,
    pub entry_content_only_acknowledged: bool,
}

impl Check for Purge {
    fn check(&self) -> Result<(), Rule> {
        rule!(self.expected_revision >= 1, "REQUEST_VALIDATION_FAILED", "expected_revision");
        let seen = self.entry_content_only_acknowledged;
        rule!(seen, "PRIVATE_LIST_ACKNOWLEDGEMENT_REQUIRED", "entry_content_only_acknowledged");
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PurgeReceipt {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub list_id: Identifier,
    pub list_revision: i64,
    pub list_sha256: Digest,
    pub plan_sha256: Digest,
    pub inventory_sha256: Digest,
    pub entry_payloads_removed: i64,
    pub match_keys_removed: i64,
    pub removed_at: At,
    pub removed_by: Identifier,
    pub scope: String,
    pub secure_delete_enabled: bool,
    pub wal_scrub_verified: bool,
    pub backups_erased: bool,
    pub exported_copies_recalled: bool,
    pub governance_and_case_evidence_retained: bool,
    pub sha256: Digest,
}

fn unfinished() -> Error {
    Error::missing("PRIVATE_LIST_PURGE_NOT_FOUND", "Las entradas de esta lista no se han borrado.")
}

fn damaged() -> Error {
    Error::integrity(
        "PRIVATE_LIST_PURGE_INTEGRITY_INVALID",
        "El comprobante del borrado no coincide con su sello. Avísanos para revisarlo.",
    )
}

fn kept(tx: &Tx, list: &str) -> Result<Option<PurgeReceipt>> {
    let row = tx.one(
        "SELECT payload_json, sha256, list_revision, principal_id FROM private_list_purge
         WHERE tenant_id = ? AND list_id = ?",
        (tx.tenant()?, list),
        |row| {
            let text = |at| row.get::<_, String>(at);
            Ok((text(0)?, text(1)?, row.get::<_, i64>(2)?, text(3)?))
        },
    )?;
    let Some((payload, sha256, revision, person)) = row else { return Ok(None) };
    traza_kit::canon::verify_sealed(&payload, "sha256", &sha256).map_err(|_| damaged())?;
    let receipt: PurgeReceipt = serde_json::from_str(&payload).map_err(|_| damaged())?;
    let bound = receipt.list_id == *list
        && receipt.list_revision == revision
        && receipt.removed_by == *person
        && card(tx, list, Some(revision))?.sha256 == receipt.list_sha256;
    if bound { Ok(Some(receipt)) } else { Err(damaged()) }
}

pub fn receipt(tx: &Tx, list: &str) -> Result<PurgeReceipt> {
    scope(tx, MANAGE)?;
    card(tx, list, None)?;
    kept(tx, list)?.ok_or_else(unfinished)
}

/// What a command erased, for who sent it and lost the answer.
pub fn operation(tx: &Tx, key: &str, request: &str) -> Result<PurgeReceipt> {
    let tenant = scope(tx, MANAGE)?;
    let row = tx.one(
        "SELECT list_id, principal_id, request_sha256 FROM private_list_purge
         WHERE tenant_id = ? AND key_hash = ?",
        (tenant, digest(&key)),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?, row.get::<_, String>(2)?)),
    )?;
    let (list, person, stored) = row.ok_or_else(unfinished)?;
    if person != tx.principal_id()? || stored != request {
        return Err(Error::conflict(
            "PRIVATE_LIST_PURGE_KEY_CONFLICT",
            "Esa clave ya se usó para otra solicitud.",
        ));
    }
    kept(tx, &list)?.ok_or_else(unfinished)
}

/// Digest of every row that would go or that shows where the list was used. What the rows say
/// is hashed one at a time and never copied anywhere.
fn inventory(tx: &Tx, list: &str) -> Result<Digest> {
    let mut hasher = Sha256::new();
    for (table, order) in [
        ("private_list_entry_revision", "entry_id, revision"),
        ("private_list_match_key", "entry_id, revision, kind, value"),
        ("private_list_case_use", "case_id, case_revision, check_id, evidence_id"),
    ] {
        tx.all(
            &format!("SELECT * FROM {table} WHERE tenant_id = ? AND list_id = ? ORDER BY {order}"),
            (tx.tenant()?, list),
            |row| {
                let columns = row.as_ref().column_count();
                let values = (0..columns).map(|at| row.get_ref(at).map(plain));
                let values = values.collect::<traza_kit::rusqlite::Result<Vec<Value>>>()?;
                hasher.update(json!([table, values]).to_string());
                hasher.update(b"\n");
                Ok(())
            },
        )?;
    }
    let hash: String = hasher.finalize().iter().map(|byte| format!("{byte:02x}")).collect();
    Digest::new(hash).map_err(Error::internal)
}

fn plain(value: ValueRef<'_>) -> Value {
    match value {
        ValueRef::Integer(number) => json!(number),
        ValueRef::Real(number) => json!(number),
        ValueRef::Text(text) => json!(String::from_utf8_lossy(text)),
        ValueRef::Null | ValueRef::Blob(_) => Value::Null,
    }
}

pub fn plan(tx: &Tx, list: &str) -> Result<PurgePlan> {
    let tenant = scope(tx, MANAGE)?;
    let head = card(tx, list, None)?;
    let prior = kept(tx, list)?;
    let args = (tenant, list);
    let (entries, bytes) = tx
        .one(
            &format!(
                "SELECT count(*), coalesce(sum(length(cast(payload_json AS BLOB))), 0)
                 FROM private_list_entry_revision
                 WHERE tenant_id = ? AND list_id = ? AND payload_json <> '{PURGED}'"
            ),
            args,
            |row| Ok((row.get::<_, i64>(0)?, row.get::<_, i64>(1)?)),
        )?
        .unwrap_or_default();
    let keys = tx.count(
        "SELECT count(*) FROM private_list_match_key WHERE tenant_id = ? AND list_id = ?",
        args,
    )?;
    let (uses, cases) = tx
        .one(
            "SELECT count(*), count(DISTINCT case_id) FROM private_list_case_use
             WHERE tenant_id = ? AND list_id = ?",
            args,
            |row| Ok((row.get::<_, i64>(0)?, row.get::<_, i64>(1)?)),
        )?
        .unwrap_or_default();
    let holds = tx.count(
        "SELECT count(*) FROM lifecycle_hold h WHERE h.tenant_id = ?1 AND h.released_at IS NULL
           AND EXISTS (SELECT 1 FROM private_list_case_use u WHERE u.tenant_id = h.tenant_id
             AND u.case_id = h.case_id AND u.list_id = ?2)",
        args,
    )?;
    let bounded =
        entries <= MAX_ENTRIES && keys <= MAX_KEYS && uses <= MAX_USES && bytes <= MAX_BYTES;
    let today = tx.now().date();
    let blockers: Vec<Blocker> = [
        (Blocker::NotRetired, head.status != ListStatus::Retired),
        (Blocker::NotDue, head.metadata.retain_until >= today),
        (Blocker::Held, holds > 0),
        (Blocker::TooLarge, !bounded),
        (Blocker::Purged, prior.is_some()),
    ]
    .into_iter()
    .filter_map(|(blocker, on)| on.then_some(blocker))
    .collect();
    seal(&json!({
        "schema_version": "private-list-purge-plan/1",
        "tenant_id": tenant,
        "list_id": list,
        "list_revision": head.revision,
        "list_sha256": head.sha256,
        "content_version": head.content_version,
        "evaluated_on": today,
        "retain_until": head.metadata.retain_until,
        "entry_revisions": entries,
        "match_keys": keys,
        "entry_payload_bytes": bytes,
        "case_uses": uses,
        "linked_cases": cases,
        "active_holds": holds,
        "inventory_sha256": if bounded { Some(inventory(tx, list)?) } else { None },
        "eligible": blockers.is_empty(),
        "blockers": blockers,
        "prior_receipt_sha256": prior.map(|prior| prior.sha256),
    }))
}

/// Deleted pages are overwritten, so what they said cannot be read from the file.
pub(super) fn overwrite_deleted(tx: &Tx) -> Result<()> {
    tx.value::<i64>("PRAGMA secure_delete = ON", [])?;
    if tx.value::<i64>("PRAGMA secure_delete", [])? == Some(1) {
        return Ok(());
    }
    Err(Error::integrity(
        "PRIVATE_LIST_PURGE_SECURE_DELETE_UNAVAILABLE",
        "No se pudo asegurar el borrado. No se borró nada.",
    ))
}

pub fn purge(tx: &Tx, list: &str, body: &Purge, key: &Key) -> Result<PurgeReceipt> {
    let tenant = scope(tx, MANAGE)?;
    let request = request_hash(&format!("purge:{list}"), body);
    match operation(tx, key.as_str(), &request) {
        Err(error) if error.is("PRIVATE_LIST_PURGE_NOT_FOUND") => {}
        answered => return answered,
    }
    if body.confirm_list_id != *list {
        return Err(Error::invalid(
            "PRIVATE_LIST_PURGE_CONFIRMATION",
            "La confirmación es de otra lista. Abre de nuevo la que quieres borrar.",
        ));
    }
    let plan = plan(tx, list)?;
    if plan.list_revision != body.expected_revision || plan.sha256 != body.plan_sha256 {
        return Err(Error::conflict(
            "PRIVATE_LIST_PURGE_PLAN_CHANGED",
            "La lista cambió después de que la revisaste. Mira otra vez qué se borraría.",
        ));
    }
    if let Some(blocker) = plan.blockers.first() {
        return Err(Error::conflict("PRIVATE_LIST_PURGE_BLOCKED", blocker.label())
            .with("blockers", json!(plan.blockers)));
    }
    overwrite_deleted(tx)?;
    let receipt: PurgeReceipt = seal(&json!({
        "schema_version": "private-list-purge-receipt/1",
        "tenant_id": tenant,
        "list_id": list,
        "list_revision": plan.list_revision,
        "list_sha256": plan.list_sha256,
        "plan_sha256": plan.sha256,
        "inventory_sha256": plan.inventory_sha256,
        "entry_payloads_removed": plan.entry_revisions,
        "match_keys_removed": plan.match_keys,
        "removed_at": tx.now(),
        "removed_by": tx.principal_id()?,
        "scope": "current_sqlite_entry_payloads_and_match_keys",
        "secure_delete_enabled": true,
        "wal_scrub_verified": false,
        "backups_erased": false,
        "exported_copies_recalled": false,
        "governance_and_case_evidence_retained": true,
    }))?;
    tx.run(
        "INSERT INTO private_list_purge VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tenant,
            list,
            plan.list_revision,
            tx.principal_id()?,
            digest(&key.as_str()),
            request,
            receipt.sha256.as_str(),
            canonical(&receipt),
        ),
    )?;
    erase(tx, list, None, (plan.entry_revisions, plan.match_keys))?;
    tx.audit(
        Event::new("private_list.entry_content_purged", MANAGE, "private_list", list)
            .reason("expired_private_list_entry_content")
            .meta("receipt_sha256", &receipt.sha256)
            .meta("plan_sha256", &plan.sha256)
            .meta("entry_payloads_removed", plan.entry_revisions)
            .meta("match_keys_removed", plan.match_keys)
            .meta("backups_erased", false),
    )?;
    Ok(receipt)
}

/// Leaves tombstones where the entries were: all of them, or every revision of one. The
/// receipt that allows it is already written.
pub(super) fn erase(tx: &Tx, list: &str, entry: Option<&str>, expected: (i64, i64)) -> Result<()> {
    let args = (tx.tenant()?, list, entry);
    let keys = tx.run(
        "DELETE FROM private_list_match_key
         WHERE tenant_id = ?1 AND list_id = ?2 AND (?3 IS NULL OR entry_id = ?3)",
        args,
    )?;
    let entries = tx.run(
        &format!(
            "UPDATE private_list_entry_revision SET payload_json = '{PURGED}'
             WHERE tenant_id = ?1 AND list_id = ?2 AND (?3 IS NULL OR entry_id = ?3)
               AND payload_json <> '{PURGED}'"
        ),
        args,
    )?;
    if (i64::try_from(entries), i64::try_from(keys)) == (Ok(expected.0), Ok(expected.1)) {
        return Ok(());
    }
    Err(Error::integrity(
        "PRIVATE_LIST_PURGE_COUNT_MISMATCH",
        "La lista cambió mientras se borraba. No se borró nada.",
    ))
}

/// Whether the content of a list is gone, with who erased it and when.
pub fn erased(tx: &Tx, list: &str) -> Result<Option<PurgeReceipt>> {
    scope(tx, "private_list:read")?;
    if store::is_purged(tx, list)? { kept(tx, list) } else { Ok(None) }
}
