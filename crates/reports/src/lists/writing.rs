//! What every change to a list writes: a new revision of its card and, when entries change, a
//! new version of its content. All of it or none.

use std::collections::HashMap;

use serde_json::{Value, json};
use traza_cases::seal;
use traza_db::{Event, Key, Tx};
use traza_kit::{Digest, Error, Identifier, Result, canonical, digest};

use super::{
    model::{
        Change, Changed, Entry, EntryContent, EntryStatus, ImportReceipt, ListStatus, MAX_ENTRIES,
        Metadata, PrivateList, Reason, Source, Version, manifest, review_due,
    },
    store::{self, version},
};

pub const MANAGE: &str = "private_list:manage";

/// One entry that changes with the next version.
pub struct EntryChange {
    pub previous: Option<Entry>,
    /// `Err` holds why the entry leaves the list.
    pub content: std::result::Result<EntryContent, Reason>,
}

/// Seals a record and gives it back with the text to store.
fn record<T: serde::de::DeserializeOwned>(value: &Value) -> Result<(T, String, String)> {
    let (sealed, sha256) = traza_kit::canon::seal(value.clone(), "sha256");
    Ok((seal(value)?, sha256, canonical(&sealed)))
}

/// What changes on the card of a list.
pub struct NextCard<'a> {
    pub change: Change,
    pub reason: &'a Reason,
    pub metadata: Option<&'a Metadata>,
    /// Version, digest and number of entries, when they change.
    pub content: Option<(i64, Option<String>, usize)>,
}

pub fn write_card(
    tx: &Tx,
    prior: Option<&PrivateList>,
    id: &str,
    next: &NextCard,
) -> Result<PrivateList> {
    let metadata = next
        .metadata
        .or(prior.map(|prior| &prior.metadata))
        .ok_or_else(|| Error::internal("a list needs its data"))?;
    // Whoever changes the entries or confirms them has just looked at the list.
    let looked = matches!(next.change, Change::Created | Change::Reviewed | Change::Content);
    let reviewed = prior.filter(|_| !looked).map_or(tx.now(), |prior| prior.reviewed_at);
    let (number, manifest, active) = match (&next.content, prior) {
        (Some((number, manifest, active)), _) => (*number, json!(manifest), json!(active)),
        (None, Some(prior)) => {
            (prior.content_version, json!(prior.manifest_sha256), json!(prior.active_entries))
        }
        (None, None) => (0, Value::Null, json!(0)),
    };
    let retired = next.change == Change::Retired;
    let (card, sha256, text): (PrivateList, _, _) = record(&json!({
        "schema_version": "private-list/1",
        "tenant_id": tx.tenant()?,
        "list_id": id,
        "revision": prior.map_or(1, |prior| prior.revision + 1),
        "status": if retired { ListStatus::Retired } else { ListStatus::Active },
        "metadata": metadata,
        "content_version": number,
        "manifest_sha256": manifest,
        "active_entries": active,
        "reviewed_at": reviewed,
        "review_due_on": review_due(reviewed, metadata.review_cadence_days),
        "change": next.change,
        "reason": next.reason,
        "updated_by": tx.principal_id()?,
        "updated_at": tx.now(),
        "previous_sha256": prior.map(|prior| &prior.sha256),
    }))?;
    tx.run(
        "INSERT INTO private_list_revision VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tx.tenant()?,
            id,
            card.revision,
            card.status,
            card.content_version,
            card.metadata.retain_until.to_string(),
            card.review_due_on.to_string(),
            tx.principal_id()?,
            sha256,
            text,
        ),
    )?;
    Ok(card)
}

/// Remembers the command and leaves its mark in the history.
pub fn finish(
    tx: &Tx,
    command: (&Key, &str, String),
    event: &str,
    details: Value,
    changed: Changed,
) -> Result<Changed> {
    let (key, action, request) = command;
    let card = &changed.list;
    tx.run(
        "INSERT INTO private_list_operation VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tx.tenant()?,
            digest(&key.as_str()),
            tx.principal_id()?,
            request,
            action,
            card.list_id.as_str(),
            card.revision,
            changed.version.as_ref().map(|version| version.version),
        ),
    )?;
    let mut entry =
        Event::new(&format!("private_list.{event}"), MANAGE, "private_list", &card.list_id)
            .reason("tenant_private_list")
            .meta("revision", card.revision)
            .meta("sha256", &card.sha256)
            .meta("content_version", card.content_version);
    for (name, value) in details.as_object().into_iter().flatten() {
        entry = entry.meta(name, value);
    }
    tx.audit(entry)?;
    Ok(changed)
}

fn write_entry(tx: &Tx, card: &PrivateList, number: i64, change: &EntryChange) -> Result<Entry> {
    let previous = change.previous.as_ref();
    let content = change.content.as_ref().ok();
    let key = match (content, previous) {
        (Some(content), _) => content.key_sha256(),
        (None, Some(previous)) => previous.key_sha256.to_string(),
        (None, None) => return Err(Error::internal("only an existing entry can leave the list")),
    };
    let person = tx.principal_id()?;
    let id = previous.map_or_else(|| tx.id("plentry"), |entry| entry.entry_id.to_string());
    let (entry, _, _): (Entry, _, _) = record(&json!({
        "schema_version": "private-list-entry/1",
        "tenant_id": tx.tenant()?,
        "list_id": card.list_id,
        "entry_id": id,
        "revision": previous.map_or(1, |entry| entry.revision + 1),
        "list_version": number,
        "status": if content.is_some() { EntryStatus::Active } else { EntryStatus::Removed },
        "key_sha256": key,
        "content": content,
        "removal_reason": change.content.as_ref().err(),
        "added_by": previous.map_or(person, |entry| entry.added_by.as_str()),
        "updated_by": person,
        "updated_at": tx.now(),
        "previous_sha256": previous.map(|entry| &entry.sha256),
    }))?;
    Ok(entry)
}

/// One new version with all these changes, or none of them.
pub fn commit(
    tx: &Tx,
    prior: &PrivateList,
    changes: &[EntryChange],
    origin: (Source, Option<&ImportReceipt>),
    reason: &Reason,
) -> Result<Changed> {
    let number = prior.content_version + 1;
    let (before, _) = store::entries(tx, &prior.list_id, prior.content_version)?;
    let mut active: HashMap<Identifier, (Digest, Digest)> =
        before.into_iter().map(|e| (e.entry_id, (e.key_sha256, e.sha256))).collect();
    let (mut added, mut updated, mut removed) = (0, 0, 0);
    let mut written = Vec::with_capacity(changes.len());
    for change in changes {
        let entry = write_entry(tx, prior, number, change)?;
        if entry.content.is_none() {
            active.remove(&entry.entry_id);
            removed += 1;
        } else {
            let now = (entry.key_sha256.clone(), entry.sha256.clone());
            match active.insert(entry.entry_id.clone(), now) {
                Some(_) => updated += 1,
                None => added += 1,
            }
        }
        written.push(entry);
    }
    let mut keys: Vec<_> = active.values().map(|(key, _)| key.as_str()).collect();
    keys.sort_unstable();
    if keys.windows(2).any(|pair| pair[0] == pair[1]) {
        return Err(duplicate(None));
    }
    if active.len() > MAX_ENTRIES {
        return Err(Error::invalid(
            "PRIVATE_LIST_ENTRY_LIMIT",
            "Una lista tiene como máximo 5.000 entradas vigentes.",
        ));
    }
    let digests = active.iter().map(|(id, (_, sha256))| (id.to_string(), sha256.to_string()));
    let manifest = manifest(digests.collect());
    let next = NextCard {
        change: Change::Content,
        reason,
        metadata: None,
        content: Some((number, Some(manifest.clone()), active.len())),
    };
    let list = write_card(tx, Some(prior), &prior.list_id, &next)?;
    let previous = match prior.content_version {
        0 => None,
        last => Some(version(tx, &prior.list_id, last)?.sha256),
    };
    let (version, sha256, text): (Version, _, _) = record(&json!({
        "schema_version": "private-list-version/1",
        "tenant_id": tx.tenant()?,
        "list_id": prior.list_id,
        "version": number,
        "list_revision": list.revision,
        "source": origin.0,
        "active_entries": active.len(),
        "added": added,
        "updated": updated,
        "removed": removed,
        "manifest_sha256": manifest,
        "import_receipt": origin.1,
        "reason": reason,
        "created_by": tx.principal_id()?,
        "created_at": tx.now(),
        "previous_sha256": previous,
    }))?;
    let (tenant, id) = (tx.tenant()?, prior.list_id.as_str());
    tx.run(
        "INSERT INTO private_list_version VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (tenant, id, number, list.revision, tx.principal_id()?, &manifest, sha256, text),
    )?;
    for entry in &written {
        save_entry(tx, entry)?;
    }
    Ok(Changed { list, version: Some(version) })
}

fn save_entry(tx: &Tx, entry: &Entry) -> Result<()> {
    let place = (entry.tenant_id.as_str(), entry.list_id.as_str(), entry.entry_id.as_str());
    tx.run(
        "INSERT INTO private_list_entry_revision VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            place.0,
            place.1,
            place.2,
            entry.revision,
            entry.list_version,
            entry.status,
            entry.key_sha256.as_str(),
            entry.sha256.as_str(),
            canonical(entry),
        ),
    )?;
    for (kind, value) in entry.content.iter().flat_map(EntryContent::match_keys) {
        tx.run(
            "INSERT INTO private_list_match_key VALUES (?, ?, ?, ?, ?, ?)",
            (place.0, place.1, place.2, entry.revision, kind, value),
        )?;
    }
    Ok(())
}

pub fn duplicate(entry: Option<&Identifier>) -> Error {
    let error = Error::conflict(
        "PRIVATE_LIST_ENTRY_DUPLICATE",
        "Esa empresa ya está en la lista. Edita su entrada en lugar de agregar otra.",
    );
    match entry {
        Some(id) => error.with("entry_id", id.as_str()),
        None => error,
    }
}
