//! Application state: one SQLite file, one writer, many readers.
//!
//! Every repository function takes a [`Tx`]. A transaction carries the person acting, the
//! workspace, the instant and whether it may write, so tenant scope is never a parameter that
//! a caller can forget.

mod actor;
mod audit;
mod lease;
mod once;
mod owned;
mod people;
mod secret;
mod tx;
mod vault;

use std::{path::Path, sync::Arc, time::Duration};

use parking_lot::{Condvar, Mutex};
use rusqlite::{Connection, OpenFlags, functions::FunctionFlags};
use traza_kit::{At, Error, Result, sha256};

/// Days that the daily copy of an installation stays. Its privacy page says it too.
pub const COPY_DAYS: usize = 14;

pub use actor::{Actor, Principal, ROLES, Role, looking, permissions_for};
pub use audit::{AuditEvent, AuditInput, ChainCheck, Event, HashRef, ResourceRef, sealed};
pub use lease::Lease;
pub use once::Key;
pub use owned::{Owned, erase, owned};
pub use people::{Names, Person};
pub use rusqlite::{self, Row, named_params, params, params_from_iter};
pub use secret::{Pepper, write_private};
pub use tx::{Tx, json_column};
pub use vault::{Safe, Vault};

include!(concat!(env!("OUT_DIR"), "/migrations.rs"));

const READERS: usize = 8;
const FOLD: &str = "PRAGMA wal_checkpoint(TRUNCATE)";

/// Handle to the application database. Cloning is cheap.
#[derive(Clone)]
pub struct Db(Arc<Inner>);

struct Inner {
    writer: Mutex<Connection>,
    idle: Mutex<Vec<Connection>>,
    returned: Condvar,
}

impl Db {
    /// Opens the file, creating it if needed, and applies pending migrations.
    pub fn open(path: &Path, durable: bool) -> Result<Self> {
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent)?;
        }
        let mut writer = connect(path, durable, false)?;
        if migrate(&mut writer)? {
            rewrite(&writer);
        }
        let idle =
            (0..READERS).map(|_| connect(path, durable, true)).collect::<Result<Vec<_>>>()?;
        Ok(Self(Arc::new(Inner {
            writer: Mutex::new(writer),
            idle: Mutex::new(idle),
            returned: Condvar::new(),
        })))
    }

    /// Runs a consistent read.
    pub fn read<T>(&self, actor: &Actor, work: impl FnOnce(&Tx) -> Result<T>) -> Result<T> {
        blocking(|| {
            let reader = Reader::take(&self.0)?;
            let tx = reader.connection().unchecked_transaction()?;
            work(&Tx::new(&tx, actor, false)?)
        })
    }

    /// Runs a write. Everything commits together, or nothing does.
    pub fn write<T>(&self, actor: &Actor, work: impl FnOnce(&Tx) -> Result<T>) -> Result<T> {
        blocking(|| {
            let mut writer = self.0.writer.lock();
            let tx = writer.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)?;
            let out = work(&Tx::new(&tx, actor, true)?)?;
            tx.commit()?;
            Ok(out)
        })
    }

    /// Writes a consistent copy of the whole database to `target`.
    pub fn backup(&self, target: &Path) -> Result<()> {
        blocking(|| {
            let reader = Reader::take(&self.0)?;
            let mut copy = Connection::open(target)?;
            rusqlite::backup::Backup::new(reader.connection(), &mut copy)?.run_to_completion(
                256,
                Duration::from_millis(5),
                None,
            )?;
            Ok(())
        })
    }

    /// Structural and referential check of the file.
    pub fn check(&self) -> Result<()> {
        blocking(|| {
            let reader = Reader::take(&self.0)?;
            let state: String =
                reader.connection().query_row("PRAGMA quick_check(1)", [], |row| row.get(0))?;
            let orphan = reader.connection().prepare("PRAGMA foreign_key_check")?.exists([])?;
            if state == "ok" && !orphan {
                return Ok(());
            }
            Err(Error::integrity(
                "DATABASE_DAMAGED",
                "El archivo del espacio de trabajo está dañado.",
            ))
        })
    }

    /// Folds the write-ahead log into the main file and empties it. Until then the log still has
    /// what was erased.
    pub fn checkpoint(&self) -> Result<()> {
        blocking(|| Ok(self.0.writer.lock().query_row(FOLD, [], |_| Ok(()))?))
    }
}

/// A pooled reader that returns itself.
struct Reader<'a> {
    pool: &'a Inner,
    connection: Option<Connection>,
}

impl<'a> Reader<'a> {
    fn take(pool: &'a Inner) -> Result<Self> {
        let mut idle = pool.idle.lock();
        while idle.is_empty() {
            if pool.returned.wait_for(&mut idle, Duration::from_secs(5)).timed_out() {
                return Err(Error::unavailable(
                    "DATABASE_BUSY",
                    "El espacio de trabajo está ocupado. Intenta de nuevo en unos segundos.",
                ));
            }
        }
        let connection = idle.pop();
        Ok(Self { pool, connection })
    }

    fn connection(&self) -> &Connection {
        self.connection.as_ref().expect("a taken reader holds its connection")
    }
}

impl Drop for Reader<'_> {
    fn drop(&mut self) {
        if let Some(connection) = self.connection.take() {
            self.pool.idle.lock().push(connection);
            self.pool.returned.notify_one();
        }
    }
}

/// SQLite calls block. Tell the async runtime so other requests keep moving.
fn blocking<T>(work: impl FnOnce() -> T) -> T {
    match tokio::runtime::Handle::try_current() {
        Ok(handle) if handle.runtime_flavor() == tokio::runtime::RuntimeFlavor::MultiThread => {
            tokio::task::block_in_place(work)
        }
        _ => work(),
    }
}

fn connect(path: &Path, durable: bool, read_only: bool) -> Result<Connection> {
    let flags = if read_only {
        OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX
    } else {
        OpenFlags::SQLITE_OPEN_READ_WRITE
            | OpenFlags::SQLITE_OPEN_CREATE
            | OpenFlags::SQLITE_OPEN_NO_MUTEX
    };
    let connection = Connection::open_with_flags(path, flags)?;
    connection.busy_timeout(Duration::from_secs(5))?;
    connection.set_prepared_statement_cache_capacity(256);
    connection.execute_batch(
        "PRAGMA foreign_keys = ON; PRAGMA cache_size = -32000; PRAGMA mmap_size = 67108864;
         PRAGMA temp_store = MEMORY;",
    )?;
    if !read_only {
        connection.query_row("PRAGMA journal_mode = WAL", [], |_| Ok(()))?;
        // What somebody erases is overwritten, and not only forgotten.
        connection.query_row("PRAGMA secure_delete = ON", [], |_| Ok(()))?;
        connection.execute_batch(if durable {
            "PRAGMA synchronous = FULL"
        } else {
            "PRAGMA synchronous = NORMAL"
        })?;
    }
    let pure = FunctionFlags::SQLITE_UTF8 | FunctionFlags::SQLITE_DETERMINISTIC;
    // Exact comparison of stored deadlines. An unreadable deadline counts as already expired.
    connection.create_scalar_function("cpdi_utc_deadline", 1, pure, |context| {
        Ok(context
            .get::<Option<String>>(0)?
            .map(|value| At::parse(&value).map(At::stamp).unwrap_or_default()))
    })?;
    // Accent-insensitive comparison for names typed by people.
    connection.create_scalar_function("fold", 1, pure, |context| {
        Ok(context.get::<Option<String>>(0)?.map(|value| traza_kit::text::fold(&value)))
    })?;
    Ok(connection)
}

/// Writes the whole file again after an update. Earlier versions only forgot what people erased,
/// and its bytes were still there.
fn rewrite(connection: &Connection) {
    // It works on a file and not in memory, because the database may be large.
    let done = connection
        .execute_batch("PRAGMA temp_store = FILE; VACUUM; PRAGMA temp_store = MEMORY;")
        .and_then(|()| connection.query_row(FOLD, [], |_| Ok(())));
    if let Err(error) = done {
        tracing::warn!(%error, "the database was not written again after its update");
    }
}

/// Brings the file up to date, and says whether it was in use before that.
fn migrate(connection: &mut Connection) -> Result<bool> {
    connection.execute_batch(
        "CREATE TABLE IF NOT EXISTS schema_migration (
            migration_id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, applied_at TEXT NOT NULL)",
    )?;
    let applied: Vec<String> = connection
        .prepare("SELECT migration_id FROM schema_migration")?
        .query_map([], |row| row.get(0))?
        .collect::<Result<_, _>>()?;
    if applied.iter().any(|id| !MIGRATIONS.iter().any(|(known, _)| known == id)) {
        return Err(Error::integrity(
            "DATABASE_NEWER",
            "Una versión más nueva de Traza ya usó este espacio de trabajo. Actualiza el programa.",
        ));
    }
    let mut changed = false;
    for (id, sql) in MIGRATIONS {
        let digest = sha256(sql);
        let applied = connection
            .query_row("SELECT sha256 FROM schema_migration WHERE migration_id = ?", [id], |row| {
                row.get::<_, String>(0)
            })
            .map(Some)
            .or_else(|error| match error {
                rusqlite::Error::QueryReturnedNoRows => Ok(None),
                error => Err(error),
            })?;
        match applied {
            Some(applied) if applied == digest => continue,
            Some(_) => {
                return Err(Error::integrity(
                    "MIGRATION_CHECKSUM_DRIFT",
                    "El archivo del espacio de trabajo viene de otra versión de Traza.",
                )
                .with("migration", *id));
            }
            None => {}
        }
        let tx = connection.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)?;
        tx.execute_batch(sql)?;
        tx.execute(
            "INSERT INTO schema_migration VALUES (?, ?, ?)",
            params![id, digest, At::now()],
        )?;
        tx.commit()?;
        tracing::info!(migration = id, "migration applied");
        changed = true;
    }
    Ok(changed && !applied.is_empty())
}
