//! Erasing one person or company from every version of a list, as data protection law lets them
//! ask. The rest of the list stays in use.

use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_cases::{folder::VISIBLE, seal};
use traza_db::{Event, Key, Tx};
use traza_kit::{
    At, Check, Digest, Error, Identifier, List, Result, Rule, canonical, choice, rule,
};

use super::{
    model::{EntryStatus, ListStatus, PrivateList, Reason, Source},
    purge::{erase, overwrite_deleted},
    store::{self, PURGED, card, scope},
    text::Line,
    writing::{EntryChange, MANAGE, commit},
};

pub type Request = Line<3, 120>;

choice! {
    pub enum Blocker {
        Held = "ACTIVE_CASE_HOLD" => "Un caso que encontró esta entrada tiene una orden de conservación.",
        Erased = "ALREADY_ERASED" => "Esta entrada ya se borró.",
        Purged = "ALREADY_PURGED" => "Ya se borró el contenido de toda la lista.",
    }
}

/// A case that found the entry. It keeps the name it found as evidence.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FoundIn {
    pub case_id: Identifier,
    pub title: String,
    /// Only for the page, because two cases may have the same title.
    #[serde(skip)]
    pub changed_at: Option<At>,
}

/// Exactly what would be erased for one entry.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ErasurePlan {
    pub schema_version: String,
    pub list_id: Identifier,
    pub list_revision: i64,
    pub list_sha256: Digest,
    pub content_version: i64,
    pub entry_id: Identifier,
    pub entry_revisions: i64,
    pub match_keys: i64,
    pub first_version: i64,
    pub last_version: i64,
    pub in_force: bool,
    /// Cases that keep what they found, the first hundred.
    pub cases: Vec<FoundIn>,
    pub cases_total: i64,
    pub active_holds: i64,
    pub eligible: bool,
    pub blockers: Vec<Blocker>,
    pub sha256: Digest,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Erase {
    pub plan_sha256: Digest,
    /// How the workspace identifies the request. It must not name the person.
    pub request_reference: Request,
    #[serde(default)]
    pub acknowledged: bool,
}

impl Check for Erase {
    fn check(&self) -> Result<(), Rule> {
        rule!(self.acknowledged, "PRIVATE_LIST_ACKNOWLEDGEMENT_REQUIRED", "acknowledged");
        Ok(())
    }
}

/// Proof of the erasure. It says what stays, and never who it was about.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ErasureReceipt {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub list_id: Identifier,
    pub list_revision: i64,
    pub entry_id: Identifier,
    pub request_reference: Request,
    pub first_version: i64,
    pub last_version: i64,
    pub entry_payloads_removed: i64,
    pub match_keys_removed: i64,
    pub cases_that_keep_it: List<Identifier, 100>,
    pub cases_total: i64,
    pub plan_sha256: Digest,
    pub removed_at: At,
    pub removed_by: Identifier,
    pub backups_erased: bool,
    pub exported_copies_recalled: bool,
    pub sha256: Digest,
}

fn damaged() -> Error {
    Error::integrity(
        "PRIVATE_LIST_ERASURE_INTEGRITY_INVALID",
        "El comprobante del borrado no coincide con su sello. Avísanos para revisarlo.",
    )
}

fn kept(tx: &Tx, list: &str, entry: &str) -> Result<Option<ErasureReceipt>> {
    let row = tx.one(
        "SELECT payload_json, sha256 FROM private_list_entry_erasure
         WHERE tenant_id = ? AND list_id = ? AND entry_id = ?",
        (tx.tenant()?, list, entry),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
    )?;
    let Some((payload, sha256)) = row else { return Ok(None) };
    traza_kit::canon::verify_sealed(&payload, "sha256", &sha256).map_err(|_| damaged())?;
    let receipt: ErasureReceipt = serde_json::from_str(&payload).map_err(|_| damaged())?;
    let bound = receipt.list_id == *list && receipt.entry_id == *entry;
    if bound { Ok(Some(receipt)) } else { Err(damaged()) }
}

pub fn receipt(tx: &Tx, list: &str, entry: &str) -> Result<ErasureReceipt> {
    scope(tx, MANAGE)?;
    card(tx, list, None)?;
    kept(tx, list, entry)?.ok_or_else(|| {
        Error::missing("PRIVATE_LIST_ERASURE_NOT_FOUND", "Esa entrada no se ha borrado.")
    })
}

/// Whether an entry was erased from every version.
pub fn is_erased(tx: &Tx, list: &str, entry: &str) -> Result<bool> {
    tx.exists(
        "SELECT 1 FROM private_list_entry_erasure
         WHERE tenant_id = ? AND list_id = ? AND entry_id = ?",
        (tx.tenant()?, list, entry),
    )
}

/// Every erasure of a list, newest first.
pub fn receipts(tx: &Tx, list: &str) -> Result<Vec<ErasureReceipt>> {
    scope(tx, MANAGE)?;
    let entries: Vec<String> = tx.values(
        "SELECT entry_id FROM private_list_entry_erasure WHERE tenant_id = ? AND list_id = ?
         ORDER BY erased_at DESC LIMIT 200",
        (tx.tenant()?, list),
    )?;
    entries.iter().map(|entry| receipt(tx, list, entry)).collect()
}

/// Cases whose evidence names the entry in any of their versions.
fn found_in(tx: &Tx, list: &str, entry: &str) -> Result<Vec<FoundIn>> {
    let rows = tx.all(
        &format!(
            "SELECT c.case_id, c.title, c.updated_at, {VISIBLE} FROM cases_case c
             WHERE c.tenant_id = ?1
               AND EXISTS (SELECT 1 FROM private_list_case_use u
                 JOIN work_revision w ON w.tenant_id = u.tenant_id AND w.case_id = u.case_id
                   AND w.revision = u.case_revision
                 WHERE u.tenant_id = c.tenant_id AND u.case_id = c.case_id AND u.list_id = ?2
                   AND instr(w.payload_json, ?3) > 0)
             ORDER BY c.updated_at DESC, c.case_id"
        ),
        (tx.tenant()?, list, entry),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?, row.get(2)?, row.get(3)?)),
    )?;
    // The title of a restricted case stays with who may open it.
    rows.into_iter()
        .map(|(id, title, changed_at, open)| {
            let case_id = Identifier::new(id).map_err(Error::internal)?;
            let title = if open { title } else { "Caso restringido".into() };
            Ok(FoundIn { case_id, title, changed_at })
        })
        .collect()
}

pub fn plan(tx: &Tx, list: &str, entry: &str) -> Result<ErasurePlan> {
    let tenant = scope(tx, MANAGE)?;
    let head = card(tx, list, None)?;
    let args = (tenant, list, entry);
    let row = tx
        .one(
            &format!(
                "SELECT count(*), sum(payload_json <> '{PURGED}'), min(list_version),
                    max(list_version) FROM private_list_entry_revision
                 WHERE tenant_id = ? AND list_id = ? AND entry_id = ?"
            ),
            args,
            |row| {
                Ok((
                    row.get::<_, i64>(0)?,
                    row.get::<_, Option<i64>>(1)?,
                    row.get::<_, Option<i64>>(2)?,
                    row.get::<_, Option<i64>>(3)?,
                ))
            },
        )?
        .filter(|row| row.0 > 0)
        .ok_or_else(store::missing_entry)?;
    let status: Option<EntryStatus> = tx.value(
        "SELECT status FROM private_list_entry_revision
         WHERE tenant_id = ? AND list_id = ? AND entry_id = ? ORDER BY revision DESC LIMIT 1",
        args,
    )?;
    let in_force = status == Some(EntryStatus::Active);
    let keys = tx.count(
        "SELECT count(*) FROM private_list_match_key
         WHERE tenant_id = ? AND list_id = ? AND entry_id = ?",
        args,
    )?;
    let cases = found_in(tx, list, entry)?;
    let mut holds = 0;
    for case in &cases {
        holds += tx.count(
            "SELECT count(*) FROM lifecycle_hold
             WHERE tenant_id = ? AND case_id = ? AND released_at IS NULL",
            (tenant, case.case_id.as_str()),
        )?;
    }
    let purged = store::is_purged(tx, list)?;
    let blockers: Vec<Blocker> = [
        (Blocker::Held, holds > 0),
        (Blocker::Erased, !purged && row.1 == Some(0)),
        (Blocker::Purged, purged),
    ]
    .into_iter()
    .filter_map(|(blocker, on)| on.then_some(blocker))
    .collect();
    seal(&json!({
        "schema_version": "private-list-entry-erasure-plan/1",
        "list_id": list,
        "list_revision": head.revision,
        "list_sha256": head.sha256,
        "content_version": head.content_version,
        "entry_id": entry,
        "entry_revisions": row.1.unwrap_or(0),
        "match_keys": keys,
        "first_version": row.2.unwrap_or(0),
        // An entry still in force belongs to every version since it came in.
        "last_version": if in_force { head.content_version } else { row.3.unwrap_or(1) - 1 },
        "in_force": in_force,
        "cases_total": cases.len(),
        "cases": cases.into_iter().take(100).collect::<Vec<_>>(),
        "active_holds": holds,
        "eligible": blockers.is_empty(),
        "blockers": blockers,
    }))
}

/// Whether the list still takes changes. A list that ended gets no new version: its entry just
/// becomes unreadable.
fn open(tx: &Tx, card: &PrivateList) -> bool {
    card.status == ListStatus::Active && !card.expired(tx.now().date())
}

/// Erases every revision of the entry. The caller folds the write-ahead log afterwards, so the
/// old pages leave the disk too.
pub fn run(tx: &Tx, list: &str, entry: &str, body: &Erase, key: &Key) -> Result<ErasureReceipt> {
    let tenant = scope(tx, MANAGE)?;
    tx.once(key, &format!("private-list-erasure:{list}:{entry}"), body, || {
        let plan = plan(tx, list, entry)?;
        if plan.sha256 != body.plan_sha256 {
            return Err(Error::conflict(
                "PRIVATE_LIST_PURGE_PLAN_CHANGED",
                "La lista cambió después de que la revisaste. Mira otra vez qué se borraría.",
            ));
        }
        if let Some(blocker) = plan.blockers.first() {
            return Err(Error::conflict("PRIVATE_LIST_PURGE_BLOCKED", blocker.label())
                .with("blockers", json!(plan.blockers)));
        }
        let mut head = card(tx, list, None)?;
        let mut revisions = plan.entry_revisions;
        if plan.in_force && open(tx, &head) {
            let previous = store::entry(tx, list, entry, head.content_version)?;
            let reason =
                Reason::new("Borrada a petición de su titular.").map_err(Error::internal)?;
            let change = EntryChange { previous: Some(previous), content: Err(reason.clone()) };
            head = commit(tx, &head, &[change], (Source::Edit, None), &reason)?.list;
            revisions += 1;
        }
        overwrite_deleted(tx)?;
        let cases: Vec<_> = plan.cases.iter().map(|case| case.case_id.clone()).collect();
        let receipt: ErasureReceipt = seal(&json!({
            "schema_version": "private-list-entry-erasure/1",
            "tenant_id": tenant,
            "list_id": list,
            "list_revision": head.revision,
            "entry_id": entry,
            "request_reference": body.request_reference,
            "first_version": plan.first_version,
            "last_version": plan.last_version,
            "entry_payloads_removed": revisions,
            "match_keys_removed": plan.match_keys,
            "cases_that_keep_it": cases,
            "cases_total": plan.cases_total,
            "plan_sha256": plan.sha256,
            "removed_at": tx.now(),
            "removed_by": tx.principal_id()?,
            "backups_erased": false,
            "exported_copies_recalled": false,
        }))?;
        tx.run(
            "INSERT INTO private_list_entry_erasure VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tenant,
                list,
                entry,
                head.revision,
                tx.principal_id()?,
                receipt.removed_at,
                receipt.sha256.as_str(),
                canonical(&receipt),
            ),
        )?;
        erase(tx, list, Some(entry), (revisions, plan.match_keys))?;
        tx.audit(
            Event::new("private_list.entry_erased", MANAGE, "private_list", list)
                .reason("data_subject_request")
                .meta("entry", entry)
                .meta("version", head.content_version)
                .meta("receipt_sha256", &receipt.sha256)
                .meta("entry_payloads_removed", revisions)
                .meta("match_keys_removed", plan.match_keys)
                .meta("cases_that_keep_it", plan.cases_total),
        )?;
        Ok(receipt)
    })
}
