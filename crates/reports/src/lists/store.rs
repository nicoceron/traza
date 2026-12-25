//! Reading private lists. Every record is checked against its seal, its row and the record
//! before it, and nothing crosses to another workspace.

use std::collections::{HashMap, HashSet};

use chrono::NaiveDate;
use serde::de::DeserializeOwned;
use traza_db::Tx;
use traza_kit::{Digest, Error, Page, Result, canon, rusqlite::Row};

use super::{
    intake::Known,
    model::{Entry, EntryStatus, PrivateList, Version, manifest},
};

/// What is left of an entry whose content was erased.
pub const PURGED: &str = "{\"purged\":true}";

/// The newest revision of every entry `e` at a version, given twice as `?3` and as itself.
pub(super) const AT_VERSION: &str = "e.tenant_id = ?1 AND e.list_id = ?2 AND e.list_version = (
    SELECT MAX(x.list_version) FROM private_list_entry_revision x
    WHERE x.tenant_id = e.tenant_id AND x.list_id = e.list_id AND x.entry_id = e.entry_id
      AND x.list_version <= ?3)";

pub fn damaged() -> Error {
    Error::integrity(
        "PRIVATE_LIST_INTEGRITY_INVALID",
        "Un registro de la lista no coincide con su sello. Avísanos para revisarlo.",
    )
}

pub fn purged() -> Error {
    Error::forbidden("PRIVATE_LIST_CONTENT_PURGED", "El contenido de esta lista se borró.")
}

fn missing_list() -> Error {
    Error::missing("PRIVATE_LIST_NOT_FOUND", "Esa lista no existe en este espacio de trabajo.")
}

pub fn missing_version() -> Error {
    Error::missing("PRIVATE_LIST_VERSION_NOT_FOUND", "La lista no tiene esa versión.")
}

pub fn missing_entry() -> Error {
    Error::missing("PRIVATE_LIST_ENTRY_NOT_FOUND", "Esa entrada no está en la lista.")
}

/// A size as SQLite and the stored records count it.
pub fn int(value: usize) -> i64 {
    i64::try_from(value).unwrap_or(i64::MAX)
}

/// The workspace, once the person may do `permission` with its lists.
pub fn scope<'t>(tx: &'t Tx, permission: &str) -> Result<&'t str> {
    let tenant = tx.tenant()?;
    let active: Option<String> =
        tx.value("SELECT status FROM identity_tenant WHERE tenant_id = ?", [tenant])?;
    if active.as_deref() != Some("active") {
        return Err(Error::forbidden(
            "PRIVATE_LIST_TENANT_INACTIVE",
            "Este espacio de trabajo está cerrado.",
        ));
    }
    tx.require(permission)?;
    Ok(tenant)
}

/// A stored record that matches its seal. Failures never repeat what the record says.
fn sealed<T: DeserializeOwned>(payload: &str, sha256: &str) -> Result<T> {
    canon::verify_sealed(payload, "sha256", sha256).map_err(|_| damaged())?;
    serde_json::from_str(payload).map_err(|_| damaged())
}

/// Every record but the first one names the digest of the one before it.
fn chained(number: i64, previous: Option<&Digest>, before: Option<&str>) -> Result<()> {
    let first = number == 1 && before.is_none();
    if previous.map(Digest::as_str) == before && (first || before.is_some()) {
        Ok(())
    } else {
        Err(damaged())
    }
}

/// The card of a list as it was at `revision`, or as it is now.
pub fn card(tx: &Tx, list: &str, revision: Option<i64>) -> Result<PrivateList> {
    let tenant = tx.tenant()?;
    let row = tx.one(
        "SELECT payload_json, sha256, revision, status, content_version, retain_until,
            review_due_on, actor_id FROM private_list_revision
         WHERE tenant_id = ?1 AND list_id = ?2 AND (?3 IS NULL OR revision = ?3)
         ORDER BY revision DESC LIMIT 1",
        (tenant, list, revision),
        |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                (row.get::<_, i64>(2)?, row.get::<_, String>(3)?, row.get::<_, i64>(4)?),
                (row.get::<_, String>(5)?, row.get::<_, String>(6)?, row.get::<_, String>(7)?),
            ))
        },
    )?;
    let (payload, sha256, state, dates) = row.ok_or_else(missing_list)?;
    let card: PrivateList = sealed(&payload, &sha256)?;
    let bound = card.tenant_id == *tenant
        && card.list_id == *list
        && (card.revision, card.status.as_str(), card.content_version)
            == (state.0, state.1.as_str(), state.2)
        && (card.metadata.retain_until.to_string(), card.review_due_on.to_string())
            == (dates.0, dates.1)
        && card.updated_by == *dates.2;
    if !bound || !card.consistent() {
        return Err(damaged());
    }
    let before: Option<String> = tx.value(
        "SELECT sha256 FROM private_list_revision WHERE tenant_id = ? AND list_id = ? AND revision = ?",
        (tenant, list, card.revision - 1),
    )?;
    chained(card.revision, card.previous_sha256.as_ref(), before.as_deref())?;
    Ok(card)
}

pub fn version(tx: &Tx, list: &str, number: i64) -> Result<Version> {
    let tenant = tx.tenant()?;
    let row = tx.one(
        "SELECT payload_json, sha256, list_revision, manifest_sha256 FROM private_list_version
         WHERE tenant_id = ? AND list_id = ? AND version = ?",
        (tenant, list, number),
        |row| {
            let text = |at| row.get::<_, String>(at);
            Ok((text(0)?, text(1)?, row.get::<_, i64>(2)?, text(3)?))
        },
    )?;
    let (payload, sha256, revision, manifest) = row.ok_or_else(missing_version)?;
    let version: Version = sealed(&payload, &sha256)?;
    let bound = version.tenant_id == *tenant
        && version.list_id == *list
        && (version.version, version.list_revision) == (number, revision)
        && version.manifest_sha256 == *manifest;
    if !bound || !version.consistent() {
        return Err(damaged());
    }
    let before: Option<String> = tx.value(
        "SELECT sha256 FROM private_list_version WHERE tenant_id = ? AND list_id = ? AND version = ?",
        (tenant, list, number - 1),
    )?;
    chained(number, version.previous_sha256.as_ref(), before.as_deref())?;
    let recorded = card(tx, list, Some(revision))?;
    if recorded.content_version != number
        || recorded.manifest_sha256.as_ref() != Some(&version.manifest_sha256)
    {
        return Err(damaged());
    }
    Ok(version)
}

/// A row of `private_list_entry_revision`, read before its content is trusted.
pub(super) struct Stored {
    pub(super) entry_id: String,
    revision: i64,
    list_version: i64,
    status: EntryStatus,
    key: String,
    sha256: String,
    payload: String,
}

pub(super) const COLUMNS: &str =
    "e.entry_id, e.revision, e.list_version, e.status, e.key_sha256, e.sha256, e.payload_json";

pub(super) fn stored(row: &Row<'_>) -> traza_kit::rusqlite::Result<Stored> {
    Ok(Stored {
        entry_id: row.get(0)?,
        revision: row.get(1)?,
        list_version: row.get(2)?,
        status: row.get(3)?,
        key: row.get(4)?,
        sha256: row.get(5)?,
        payload: row.get(6)?,
    })
}

impl Stored {
    pub(super) fn open(self, tx: &Tx, list: &str) -> Result<Entry> {
        if self.payload == PURGED {
            return Err(Error::forbidden(
                "PRIVATE_LIST_CONTENT_PURGED",
                "Esta entrada se borró de todas las versiones a petición de su titular.",
            ));
        }
        let tenant = tx.tenant()?;
        let entry: Entry = sealed(&self.payload, &self.sha256)?;
        let bound = entry.tenant_id == *tenant
            && entry.list_id == *list
            && entry.entry_id == *self.entry_id
            && (entry.revision, entry.list_version) == (self.revision, self.list_version)
            && (entry.status, entry.key_sha256.as_str()) == (self.status, self.key.as_str());
        if !bound || !entry.consistent() {
            return Err(damaged());
        }
        let before: Option<String> = tx.value(
            "SELECT sha256 FROM private_list_entry_revision
             WHERE tenant_id = ? AND list_id = ? AND entry_id = ? AND revision = ?",
            (tenant, list, &self.entry_id, self.revision - 1),
        )?;
        chained(self.revision, entry.previous_sha256.as_ref(), before.as_deref())?;
        Ok(entry)
    }
}

/// Entries in force at a version, without the ones erased since. The digest covers them all.
pub fn entries(tx: &Tx, list: &str, version: i64) -> Result<(Vec<Entry>, String)> {
    let rows = if version == 0 {
        Vec::new()
    } else {
        tx.all(
            &format!(
                "SELECT {COLUMNS} FROM private_list_entry_revision e
                 WHERE {AT_VERSION} AND e.status = 'active' ORDER BY e.entry_id"
            ),
            (tx.tenant()?, list, version),
            stored,
        )?
    };
    let digest = manifest(rows.iter().map(|e| (e.entry_id.clone(), e.sha256.clone())).collect());
    let kept = rows.into_iter().filter(|row| row.payload != PURGED);
    Ok((kept.map(|row| row.open(tx, list)).collect::<Result<_>>()?, digest))
}

/// What a file is compared with: entries in force, entries that left and people erased.
pub fn known(tx: &Tx, card: &PrivateList) -> Result<Known> {
    let list = card.list_id.as_str();
    let (active, _) = entries(tx, list, card.content_version)?;
    let past = tx.all(
        &format!(
            "SELECT {COLUMNS} FROM private_list_entry_revision e
             WHERE {AT_VERSION} AND e.status = 'removed' AND e.payload_json <> '{PURGED}'
             ORDER BY e.list_version"
        ),
        (tx.tenant()?, list, card.content_version),
        stored,
    )?;
    let mut by_key = HashMap::new();
    for row in past {
        let entry = row.open(tx, list)?;
        by_key.insert(entry.key_sha256.to_string(), entry);
    }
    Ok(Known {
        active: active.into_iter().map(|e| (e.key_sha256.to_string(), e)).collect(),
        past: by_key,
        erased: erased_keys(tx, list)?,
    })
}

fn erased_keys(tx: &Tx, list: &str) -> Result<HashSet<String>> {
    let keys = tx.values(
        "SELECT DISTINCT e.key_sha256 FROM private_list_entry_erasure x
         JOIN private_list_entry_revision e
           ON e.tenant_id = x.tenant_id AND e.list_id = x.list_id AND e.entry_id = x.entry_id
         WHERE x.tenant_id = ? AND x.list_id = ?",
        (tx.tenant()?, list),
    )?;
    Ok(keys.into_iter().collect())
}

/// The newest revision of one entry at a version.
pub fn entry(tx: &Tx, list: &str, id: &str, version: i64) -> Result<Entry> {
    let row = tx.one(
        &format!(
            "SELECT {COLUMNS} FROM private_list_entry_revision e
             WHERE e.tenant_id = ?1 AND e.list_id = ?2 AND e.entry_id = ?4 AND e.list_version <= ?3
             ORDER BY e.revision DESC LIMIT 1"
        ),
        (tx.tenant()?, list, version, id),
        stored,
    )?;
    row.ok_or_else(missing_entry)?.open(tx, list)
}

/// The entry about the same company, if the list has or had one.
pub fn by_key(tx: &Tx, list: &str, version: i64, key: &str) -> Result<Option<Entry>> {
    let row = tx.one(
        &format!(
            "SELECT {COLUMNS} FROM private_list_entry_revision e
             WHERE {AT_VERSION} AND e.key_sha256 = ?4 AND e.payload_json <> '{PURGED}'
             ORDER BY e.list_version DESC LIMIT 1"
        ),
        (tx.tenant()?, list, version, key),
        stored,
    )?;
    row.map(|row| row.open(tx, list)).transpose()
}

/// Whether the whole content of the list was erased.
pub fn is_purged(tx: &Tx, list: &str) -> Result<bool> {
    tx.exists(
        "SELECT 1 FROM private_list_purge WHERE tenant_id = ? AND list_id = ?",
        (tx.tenant()?, list),
    )
}

/// Whether an error says that the entries are no longer there to read.
pub fn is_over(error: &Error) -> bool {
    error.is("PRIVATE_LIST_EXPIRED") || error.is("PRIVATE_LIST_CONTENT_PURGED")
}

/// The version whose content may be read. Earlier ones are for who manages the list.
pub fn readable(tx: &Tx, card: &PrivateList, wanted: Option<i64>) -> Result<i64> {
    if is_purged(tx, &card.list_id)? {
        return Err(purged());
    }
    if card.expired(tx.now().date()) {
        return Err(Error::forbidden(
            "PRIVATE_LIST_EXPIRED",
            "El plazo para conservar esta lista terminó y su contenido ya no se muestra.",
        ));
    }
    let version = wanted.unwrap_or(card.content_version);
    if !(0..=card.content_version).contains(&version) {
        return Err(missing_version());
    }
    if version != card.content_version {
        tx.require("private_list:manage")?;
    }
    Ok(version)
}

pub fn get(tx: &Tx, list: &str, revision: Option<i64>) -> Result<PrivateList> {
    scope(tx, "private_list:read")?;
    card(tx, list, revision)
}

pub fn list(tx: &Tx, after: &str, limit: usize) -> Result<Page<PrivateList>> {
    let tenant = scope(tx, "private_list:read")?;
    let mut ids: Vec<String> = tx.values(
        "SELECT DISTINCT list_id FROM private_list_revision WHERE tenant_id = ? AND list_id > ?
         ORDER BY list_id LIMIT ?",
        (tenant, after, int(limit) + 1),
    )?;
    let more = ids.len() > limit;
    ids.truncate(limit);
    let next_cursor = ids.last().filter(|_| more).cloned();
    let items = ids.iter().map(|id| card(tx, id, None)).collect::<Result<_>>()?;
    Ok(Page { items, next_cursor })
}

/// Numbers of revisions or versions, newest first, and where the next page starts.
fn numbers(tx: &Tx, sql: &str, list: &str, before: Option<i64>, limit: usize) -> Result<Page<i64>> {
    if before.is_some_and(|before| before < 1) {
        return Err(Error::invalid("PRIVATE_LIST_PAGE_INVALID", "Esa página no existe."));
    }
    let mut items: Vec<i64> = tx.values(sql, (tx.tenant()?, list, before, int(limit) + 1))?;
    let more = items.len() > limit;
    items.truncate(limit);
    let next_cursor = items.last().filter(|_| more).map(i64::to_string);
    Ok(Page { items, next_cursor })
}

pub fn history(
    tx: &Tx,
    list: &str,
    before: Option<i64>,
    limit: usize,
) -> Result<Page<PrivateList>> {
    get(tx, list, None)?;
    let page = numbers(
        tx,
        "SELECT revision FROM private_list_revision WHERE tenant_id = ?1 AND list_id = ?2
         AND (?3 IS NULL OR revision < ?3) ORDER BY revision DESC LIMIT ?4",
        list,
        before,
        limit,
    )?;
    let items = page.items.iter().map(|n| card(tx, list, Some(*n))).collect::<Result<_>>()?;
    Ok(Page { items, next_cursor: page.next_cursor })
}

pub fn versions(tx: &Tx, list: &str, before: Option<i64>, limit: usize) -> Result<Page<Version>> {
    get(tx, list, None)?;
    let page = numbers(
        tx,
        "SELECT version FROM private_list_version WHERE tenant_id = ?1 AND list_id = ?2
         AND (?3 IS NULL OR version < ?3) ORDER BY version DESC LIMIT ?4",
        list,
        before,
        limit,
    )?;
    let items = page.items.iter().map(|n| version(tx, list, *n)).collect::<Result<_>>()?;
    Ok(Page { items, next_cursor: page.next_cursor })
}

/// Whether the person who answers for the list still has access.
pub fn owner_available(tx: &Tx, card: &PrivateList) -> Result<bool> {
    match tx.member(&card.metadata.owner_id) {
        Ok(_) => Ok(true),
        Err(error) if error.is("ASSIGNMENT_MEMBER_UNAVAILABLE") => Ok(false),
        Err(error) => Err(error),
    }
}

/// What a comparison can find today in the version in force. `name` comes in one piece.
pub fn candidates(
    tx: &Tx,
    card: &PrivateList,
    nit: Option<&str>,
    name: &str,
    today: NaiveDate,
) -> Result<(Vec<Entry>, i64)> {
    let rows = tx.all(
        &format!(
            "SELECT DISTINCT {COLUMNS} FROM private_list_entry_revision e
             JOIN private_list_match_key k ON k.tenant_id = e.tenant_id AND k.list_id = e.list_id
               AND k.entry_id = e.entry_id AND k.revision = e.revision
             WHERE {AT_VERSION} AND e.status = 'active'
               AND ((k.kind = 'co_nit' AND k.value = ?4)
                 OR (k.kind = 'name' AND replace(k.value, ' ', '') = ?5))
             ORDER BY e.entry_id"
        ),
        (tx.tenant()?, card.list_id.as_str(), card.content_version, nit, name),
        stored,
    )?;
    let mut expired = 0;
    let mut found = Vec::new();
    for row in rows {
        let entry = row.open(tx, &card.list_id)?;
        let until = entry.content.as_ref().and_then(|content| content.valid_until);
        if until.is_some_and(|until| until < today) {
            expired += 1;
        } else {
            found.push(entry);
        }
    }
    Ok((found, expired))
}
