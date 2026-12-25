//! Records saved as sealed versions. Each one carries the digest of the version before it, so a
//! stored record that was edited, reordered or lost shows on the next read.

use serde::{Serialize, de::DeserializeOwned};
use traza_cases::digest_of;
use traza_db::{Tx, sealed};
use traza_kit::{At, Digest, Error, Page, Result, canon};

/// A kind of record with versions, and the table that keeps them.
pub(crate) trait Chained: Clone + Serialize + DeserializeOwned {
    const TABLE: &'static str;
    /// Column that identifies the record. The stored document has a field with the same name.
    const ID: &'static str;
    /// Columns that repeat a field of the stored document, with its path.
    const COLUMNS: &'static [(&'static str, &'static str)];
    /// Largest stored version, in bytes.
    const LIMIT: usize;

    fn missing() -> Error;
    fn damaged() -> Error;
    fn too_large() -> Error;
    fn stamp(&mut self) -> Stamp<'_>;
}

/// The fields that make a record a version of another.
pub(crate) struct Stamp<'a> {
    pub revision: &'a mut i64,
    pub updated_by: &'a mut String,
    pub updated_at: &'a mut At,
    pub previous_sha256: &'a mut Option<Digest>,
    pub sha256: &'a mut Digest,
}

/// Fills [`Chained::stamp`] for a record whose fields carry the usual names.
macro_rules! stamp {
    () => {
        fn stamp(&mut self) -> $crate::chain::Stamp<'_> {
            $crate::chain::Stamp {
                revision: &mut self.revision,
                updated_by: &mut self.updated_by,
                updated_at: &mut self.updated_at,
                previous_sha256: &mut self.previous_sha256,
                sha256: &mut self.sha256,
            }
        }
    };
}
pub(crate) use stamp;

/// Stands in the seal of a version that is not saved yet. [`save`] computes the real one.
pub(crate) fn unsealed() -> Result<Digest> {
    digest_of(&"")
}

/// A copy of `prior` ready to be changed and saved as the next version.
pub(crate) fn next<T: Chained>(tx: &Tx, prior: &T) -> Result<T> {
    let mut value = prior.clone();
    let stamp = value.stamp();
    *stamp.revision += 1;
    *stamp.updated_by = tx.principal_id()?.into();
    *stamp.updated_at = tx.now();
    *stamp.previous_sha256 = Some(stamp.sha256.clone());
    Ok(value)
}

/// Seals a version and stores it. The columns are read back from the sealed document, so they
/// can never say something else.
pub(crate) fn save<T: Chained>(tx: &Tx, value: &T) -> Result<T> {
    let (payload, _) = sealed(value, "sha256")?;
    if payload.len() > T::LIMIT {
        return Err(T::too_large());
    }
    let names: Vec<_> = T::COLUMNS.iter().map(|(name, _)| *name).collect();
    let values: Vec<_> = T::COLUMNS.iter().map(|(_, path)| format!("?1 ->> '{path}'")).collect();
    tx.run(
        &format!(
            "INSERT INTO {} ({}, payload_json) SELECT {}, ?1",
            T::TABLE,
            names.join(", "),
            values.join(", ")
        ),
        [&payload],
    )?;
    Ok(serde_json::from_str(&payload)?)
}

/// One version of a record, or its newest one.
pub(crate) fn load<T: Chained>(tx: &Tx, id: &str, revision: Option<i64>) -> Result<T> {
    load_with(tx, id, revision, None)
}

/// Like [`load`], looking only at versions where a column has one value.
pub(crate) fn load_with<T: Chained>(
    tx: &Tx,
    id: &str,
    revision: Option<i64>,
    only: Option<(&str, &str)>,
) -> Result<T> {
    let same: Vec<_> = T::COLUMNS
        .iter()
        .map(|(name, path)| format!("v.{name} IS v.payload_json ->> '{path}'"))
        .collect();
    let row = tx.one(
        &format!(
            "SELECT v.payload_json, v.sha256, {same}, v.revision = 1 OR p.sha256 IS NOT NULL,
                p.sha256
             FROM {table} v LEFT JOIN {table} p ON p.tenant_id = v.tenant_id
                AND p.{key} = v.{key} AND p.revision = v.revision - 1
             WHERE v.tenant_id = ?1 AND v.{key} = ?2 AND (?3 IS NULL OR v.revision = ?3)
               AND (?4 IS NULL OR v.{column} = ?4)
             ORDER BY v.revision DESC LIMIT 1",
            same = same.join(" AND "),
            table = T::TABLE,
            key = T::ID,
            column = only.map_or(T::ID, |(column, _)| column),
        ),
        (tx.tenant()?, id, revision, only.map(|(_, value)| value)),
        |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, bool>(2)? && row.get::<_, bool>(3)?,
                row.get::<_, Option<String>>(4)?,
            ))
        },
    )?;
    let (payload, sha, whole, previous) = row.ok_or_else(T::missing)?;
    canon::verify_sealed(&payload, "sha256", &sha).map_err(|_| T::damaged())?;
    let mut value: T = serde_json::from_str(&payload).map_err(|error| {
        tracing::error!(%error, table = T::TABLE, "stored version unreadable");
        T::damaged()
    })?;
    let linked = value.stamp().previous_sha256.as_deref() == previous.as_deref();
    if whole && linked { Ok(value) } else { Err(T::damaged()) }
}

/// Newest version of every record where a column has one value, in the order of their
/// identifiers and after `after`.
pub(crate) fn newest<T: Chained>(
    tx: &Tx,
    only: Option<(&str, &str)>,
    after: &str,
    limit: usize,
) -> Result<Page<T>> {
    let mut rows = tx.all(
        &format!(
            "SELECT v.{key}, max(v.revision) FROM {table} v
             WHERE v.tenant_id = ?1 AND v.{key} > ?2 AND (?3 IS NULL OR v.{column} = ?3)
             GROUP BY v.{key} ORDER BY v.{key} LIMIT ?4",
            key = T::ID,
            table = T::TABLE,
            column = only.map_or(T::ID, |(column, _)| column),
        ),
        (tx.tenant()?, after, only.map(|(_, value)| value), limit as i64 + 1),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, i64>(1)?)),
    )?;
    let more = rows.len() > limit;
    rows.truncate(limit);
    let next_cursor = rows.last().filter(|_| more).map(|(id, _)| id.clone());
    let items = rows
        .iter()
        .map(|(id, revision)| load(tx, id, Some(*revision)))
        .collect::<Result<Vec<T>>>()?;
    Ok(Page { items, next_cursor })
}

/// Versions of one record, newest first, older than `before`.
pub(crate) fn history<T: Chained>(
    tx: &Tx,
    id: &str,
    before: Option<i64>,
    limit: usize,
) -> Result<Page<T>> {
    let mut revisions: Vec<i64> = tx.values(
        &format!(
            "SELECT revision FROM {} WHERE tenant_id = ?1 AND {} = ?2
               AND (?3 IS NULL OR revision < ?3) ORDER BY revision DESC LIMIT ?4",
            T::TABLE,
            T::ID
        ),
        (tx.tenant()?, id, before, limit as i64 + 1),
    )?;
    let more = revisions.len() > limit;
    revisions.truncate(limit);
    let next_cursor = revisions.last().filter(|_| more).map(ToString::to_string);
    let items = revisions
        .into_iter()
        .map(|revision| load(tx, id, Some(revision)))
        .collect::<Result<Vec<T>>>()?;
    Ok(Page { items, next_cursor })
}
