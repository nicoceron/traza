//! Looking for entries: by words or digits, by version and by entry.

use std::collections::BTreeMap;

use traza_db::Tx;
use traza_kit::{Error, Identifier, Result};

use super::{
    model::{Entry, EntryPage, PrivateList, SearchEntries},
    store::{
        AT_VERSION, COLUMNS, PURGED, card, entry, get, int, missing_entry, readable, scope, stored,
    },
    text::normalized,
};

/// Entries in force at version `?3` that match a search. `?4` says whether there is one, `?5`
/// holds its words, all of them expected in one name, and `?6` its digits, at least three.
/// A word also counts when the name has it letter by letter, as "SAS" in "S.A.S.".
const FOUND: &str = "e.status = 'active' AND e.payload_json <> '{\"purged\":true}'
    AND (NOT ?4 OR EXISTS(
        SELECT 1 FROM private_list_match_key k WHERE k.tenant_id = e.tenant_id
          AND k.list_id = e.list_id AND k.entry_id = e.entry_id AND k.revision = e.revision
          AND ((k.kind = 'name' AND ?5 <> '{}'
              AND NOT EXISTS(SELECT 1 FROM json_each(?5) w WHERE instr(k.value, w.key) = 0
                AND instr(' ' || k.value || ' ', w.value) = 0))
            OR (k.kind = 'co_nit' AND length(?6) >= 3 AND instr(k.value, ?6) > 0))))";

fn digits(query: &str) -> String {
    query.chars().filter(char::is_ascii_digit).collect()
}

/// Each word of a search with its letters apart.
fn words(query: &str) -> Result<String> {
    let apart = |word: &str| word.chars().flat_map(|c| [' ', c]).chain([' ']).collect::<String>();
    let normal = normalized(query);
    let words = normal.split_whitespace().map(|word| (word, apart(word)));
    Ok(serde_json::to_string(&words.collect::<BTreeMap<_, _>>())?)
}

/// Entries by part of a name or of the NIT, in the order the contract publishes.
pub fn search(tx: &Tx, list: &str, body: &SearchEntries) -> Result<EntryPage> {
    let card = get(tx, list, None)?;
    let version = readable(tx, &card, body.version)?;
    let cursor = body.cursor.as_str();
    if !cursor.is_empty() && Identifier::new(cursor).is_err() {
        return Err(Error::invalid("CURSOR_INVALID", "La página solicitada no es válida."));
    }
    let query = body.query.as_str();
    let mut rows = tx.all(
        &format!(
            "SELECT {COLUMNS} FROM private_list_entry_revision e
             WHERE {AT_VERSION} AND {FOUND} AND e.entry_id > ?7 ORDER BY e.entry_id LIMIT ?8"
        ),
        (
            tx.tenant()?,
            list,
            version,
            !query.is_empty(),
            words(query)?,
            digits(query),
            cursor,
            int(*body.limit) + 1,
        ),
        stored,
    )?;
    let more = rows.len() > *body.limit;
    rows.truncate(*body.limit);
    let next_cursor = rows.last().filter(|_| more).map(|row| row.entry_id.clone());
    let items = rows.into_iter().map(|row| row.open(tx, list)).collect::<Result<_>>()?;
    Ok(EntryPage { list_id: card.list_id, version, items, next_cursor })
}

/// The same entries by name, for people: one numbered page and how many there are in all.
pub fn by_name(
    tx: &Tx,
    list: &str,
    version: i64,
    query: &str,
    page: usize,
    size: usize,
) -> Result<(Vec<Entry>, i64)> {
    scope(tx, "private_list:read")?;
    let card = card(tx, list, None)?;
    let version = readable(tx, &card, Some(version))?;
    let (words, digits) = (words(query)?, digits(query));
    let found = (tx.tenant()?, list, version, !query.is_empty(), &words, &digits);
    let total = tx.count(
        &format!(
            "SELECT count(*) FROM private_list_entry_revision e WHERE {AT_VERSION} AND {FOUND}"
        ),
        found,
    )?;
    let rows = tx.all(
        &format!(
            "SELECT {COLUMNS} FROM private_list_entry_revision e WHERE {AT_VERSION} AND {FOUND}
             ORDER BY fold(json_extract(e.payload_json, '$.content.primary_name')), e.entry_id
             LIMIT ?7 OFFSET ?8"
        ),
        (
            found.0,
            found.1,
            found.2,
            found.3,
            found.4,
            found.5,
            int(size),
            int(page.saturating_sub(1).saturating_mul(size)),
        ),
        stored,
    )?;
    let entries = rows.into_iter().map(|row| row.open(tx, list)).collect::<Result<_>>()?;
    Ok((entries, total))
}

/// Categories already in use, so people write the same ones.
pub fn categories(tx: &Tx, card: &PrivateList) -> Result<Vec<String>> {
    tx.values(
        &format!(
            "SELECT DISTINCT json_extract(e.payload_json, '$.content.category') AS category
             FROM private_list_entry_revision e
             WHERE {AT_VERSION} AND e.status = 'active' AND e.payload_json <> '{PURGED}'
             ORDER BY fold(category) LIMIT 50"
        ),
        (tx.tenant()?, card.list_id.as_str(), card.content_version),
    )
}

/// What one version changed: each entry with what it said before, up to `limit`.
pub fn changes(
    tx: &Tx,
    list: &str,
    version: i64,
    limit: i64,
) -> Result<Vec<(Entry, Option<Entry>)>> {
    scope(tx, "private_list:manage")?;
    let card = card(tx, list, None)?;
    readable(tx, &card, Some(version))?;
    let rows = tx.all(
        &format!(
            "SELECT {COLUMNS} FROM private_list_entry_revision e
             WHERE e.tenant_id = ?1 AND e.list_id = ?2 AND e.list_version = ?3
               AND e.payload_json <> '{PURGED}' ORDER BY e.entry_id LIMIT ?4"
        ),
        (tx.tenant()?, list, version, limit),
        stored,
    )?;
    rows.into_iter()
        .map(|row| {
            let now = row.open(tx, list)?;
            let before = match now.revision {
                1 => None,
                _ => Some(entry(tx, list, &now.entry_id, version - 1)?),
            };
            Ok((now, before))
        })
        .collect()
}

/// Every revision of an entry. What it said before is for who manages the list.
pub fn entry_history(tx: &Tx, list: &str, id: &str) -> Result<Vec<Entry>> {
    scope(tx, "private_list:manage")?;
    let card = card(tx, list, None)?;
    readable(tx, &card, None)?;
    let rows = tx.all(
        &format!(
            "SELECT {COLUMNS} FROM private_list_entry_revision e
             WHERE e.tenant_id = ? AND e.list_id = ? AND e.entry_id = ?
             ORDER BY e.revision DESC LIMIT 50"
        ),
        (tx.tenant()?, list, id),
        stored,
    )?;
    if rows.is_empty() {
        return Err(missing_entry());
    }
    rows.into_iter().map(|row| row.open(tx, list)).collect()
}

/// Lists by words of their name. What they hold is never searched from outside.
pub fn named(tx: &Tx, query: &str, limit: usize) -> Result<Vec<PrivateList>> {
    let tenant = scope(tx, "private_list:read")?;
    let words = words(query)?;
    let ids: Vec<String> = tx.values(
        "SELECT list_id FROM private_list_revision r
         WHERE tenant_id = ?1 AND ?2 <> '{}' AND revision = (
               SELECT MAX(revision) FROM private_list_revision x
               WHERE x.tenant_id = r.tenant_id AND x.list_id = r.list_id)
           AND NOT EXISTS(SELECT 1 FROM json_each(?2) w
               WHERE instr(fold(json_extract(r.payload_json, '$.metadata.name')), w.key) = 0)
         ORDER BY status, fold(json_extract(payload_json, '$.metadata.name')) LIMIT ?3",
        (tenant, words, int(limit)),
    )?;
    ids.iter().map(|id| card(tx, id, None)).collect()
}
