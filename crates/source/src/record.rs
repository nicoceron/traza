//! Sealed documents and the columns that index them.

use serde::{Serialize, de::DeserializeOwned};
use serde_json::{Map, Value};
use traza_db::{Key, Row, Tx, rusqlite};
use traza_kit::{Error, Page, Result, canon, digest};

/// A stored document, its digest and a JSON object with what its row says about it.
///
/// Queries select the three in that order. The object repeats fields of the document under the
/// same names, so an edited row or a replaced earlier revision does not open.
pub struct Sealed {
    text: String,
    sha256: String,
    row: String,
}

impl Sealed {
    pub fn from_row(row: &Row) -> rusqlite::Result<Self> {
        Ok(Self { text: row.get(0)?, sha256: row.get(1)?, row: row.get(2)? })
    }

    /// The document, or `None` when anything about it changed after it was saved.
    pub fn open<T: DeserializeOwned>(&self) -> Option<T> {
        canon::verify_sealed(&self.text, "sha256", &self.sha256).ok()?;
        let document: Map<String, Value> = serde_json::from_str(&self.text).ok()?;
        let row: Map<String, Value> = serde_json::from_str(&self.row).ok()?;
        if !row.iter().all(|(name, value)| document.get(name) == Some(value)) {
            return None;
        }
        serde_json::from_value(Value::Object(document)).ok()
    }
}

/// Which record a command with this key already produced: `(action, subject, revision)`.
///
/// `table` keeps the receipts of one slice. Its columns are the workspace, the digest of the
/// key, the person, the digest of the request, the action, the subject and the revision.
pub fn receipt(
    tx: &Tx,
    table: &'static str,
    key: &str,
    request: &str,
    differs: fn() -> Error,
) -> Result<Option<(String, String, i64)>> {
    let row = tx.one(
        &format!("SELECT * FROM {table} WHERE tenant_id = ? AND key_hash = ?"),
        (tx.tenant()?, digest(&key)),
        |row| {
            Ok((
                (row.get::<_, String>(2)?, row.get::<_, String>(3)?),
                (row.get(4)?, row.get(5)?, row.get(6)?),
            ))
        },
    )?;
    let Some((asked, produced)) = row else { return Ok(None) };
    if asked == (tx.principal_id()?.to_owned(), request.to_owned()) {
        return Ok(Some(produced));
    }
    Err(differs())
}

/// Remembers what a command produced, so repeating it answers the same.
pub fn remember(
    tx: &Tx,
    table: &'static str,
    key: &Key,
    request: &str,
    (action, subject, revision): (&str, &str, i64),
) -> Result<()> {
    tx.run(
        &format!("INSERT INTO {table} VALUES (?, ?, ?, ?, ?, ?, ?)"),
        (
            tx.tenant()?,
            digest(&key.as_str()),
            tx.principal_id()?,
            request,
            action,
            subject,
            revision,
        ),
    )?;
    Ok(())
}

/// Digest that ties a key to one exact command.
pub fn request(action: &str, body: &impl Serialize) -> String {
    digest(&serde_json::json!({"action": action, "body": body}))
}

/// Keeps `limit` rows out of one more, and names where to go on when there was one more.
pub fn page<T>(mut rows: Vec<T>, limit: usize, name: impl Fn(&T) -> String) -> Page<T> {
    let more = rows.len() > limit;
    rows.truncate(limit);
    let next_cursor = rows.last().filter(|_| more).map(name);
    Page { items: rows, next_cursor }
}
