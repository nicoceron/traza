//! A complete copy that is still being made. The rows of each page and the point where it goes on
//! are written at once, so a copy that stops at any moment continues exactly there.

use std::{
    io::ErrorKind,
    path::{Path, PathBuf},
};

use chrono::TimeDelta;
use rusqlite::{Connection, Transaction, params_from_iter};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, value::RawValue};
use traza_kit::{At, Error, Result, nit, sha256};

use super::{
    Kind, LiveSchema, LocalTable, Manifest,
    copy::{ID, Order, Part},
    local::{affinity, file, stored},
    query::quote,
};

/// An unfinished copy that waited longer than this starts again.
const KEPT: TimeDelta = TimeDelta::days(7);

/// Where a copy goes on.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub(super) struct State {
    order: String,
    started_at: At,
    /// When the table began to be read from beginning to end.
    whole_at: At,
    /// Only the rows that changed after this are being read.
    pub since: Option<At>,
    /// Last change that the source declared when this pass began.
    pub revision: Option<At>,
    /// Rows being read, among the parts of the order, and the last one that arrived.
    pub part: usize,
    pub after: Option<String>,
    kept: u64,
    left_out: u64,
    /// Rows that there were when this pass began, and rows that nobody had seen before.
    before: u64,
    added: u64,
    /// Digest that covers every page in order.
    sha256: String,
}

pub(super) struct Draft {
    pub state: State,
    connection: Connection,
    path: PathBuf,
}

impl Draft {
    /// The unfinished copy of this same order, if there is a recent one.
    pub(super) fn resume(root: &Path, order: &Order) -> Result<Option<Self>> {
        let path = place(root, order)?;
        if !path.exists() {
            return Ok(None);
        }
        let read = || -> Result<Self> {
            let connection = connect(&path)?;
            let state: String =
                connection.query_row("SELECT value FROM state", [], |row| row.get(0))?;
            Ok(Self { state: serde_json::from_str(&state)?, connection, path: path.clone() })
        };
        let same = |draft: &Self| {
            draft.state.order == order.digest() && At::now() - draft.state.started_at < KEPT
        };
        match read() {
            Ok(draft) if same(&draft) => Ok(Some(draft)),
            _ => erase(&path).map(|()| None),
        }
    }

    /// Begins to read the whole table.
    pub(super) fn start(root: &Path, order: &Order, today: &LiveSchema) -> Result<Self> {
        std::fs::create_dir_all(root)?;
        let path = place(root, order)?;
        erase(&path)?;
        let connection = connect(&path)?;
        let columns: Vec<String> = order
            .stored()
            .iter()
            .map(|(name, kind)| format!("{} {}", quote(name), affinity(*kind)))
            .collect();
        connection.execute_batch(&format!(
            "CREATE TABLE data ({});
             CREATE TABLE left_out (id TEXT PRIMARY KEY) WITHOUT ROWID;
             CREATE TABLE about (manifest TEXT NOT NULL);
             CREATE TABLE made (value TEXT NOT NULL);
             CREATE TABLE state (value TEXT NOT NULL);",
            columns.join(", ")
        ))?;
        let now = At::now();
        let state = State {
            order: order.digest(),
            started_at: now,
            whole_at: now,
            since: None,
            revision: today.updated_at,
            part: 0,
            after: None,
            kept: 0,
            left_out: 0,
            before: 0,
            added: 0,
            sha256: String::new(),
        };
        Self { state, connection, path }.saved()
    }

    /// Begins to read what changed after a good copy, over a duplicate of it.
    pub(super) fn renew(
        root: &Path,
        order: &Order,
        copy: &LocalTable,
        today: &LiveSchema,
    ) -> Result<Self> {
        let made = copy.made.as_ref().ok_or_else(|| Error::internal("copy without an order"))?;
        let path = place(root, order)?;
        erase(&path)?;
        std::fs::copy(copy.path(), &path)?;
        let connection = connect(&path)?;
        connection.execute_batch("CREATE TABLE state (value TEXT NOT NULL)")?;
        let state = State {
            order: order.digest(),
            started_at: At::now(),
            whole_at: made.whole_at,
            since: copy.manifest.source_updated_at,
            revision: today.updated_at,
            part: 0,
            after: None,
            kept: copy.manifest.rows,
            left_out: made.left_out,
            before: copy.manifest.rows + made.left_out,
            added: 0,
            sha256: copy.manifest.sha256.clone(),
        };
        Self { state, connection, path }.saved()
    }

    fn saved(mut self) -> Result<Self> {
        let tx = self.connection.transaction()?;
        save(&tx, &self.state)?;
        tx.commit()?;
        Ok(self)
    }

    /// Reads again what changed while the last pass was running.
    pub(super) fn again(mut self, today: &LiveSchema) -> Result<Self> {
        self.connection.execute_batch(&by_row())?;
        self.state = State {
            since: Some(self.state.revision.unwrap_or(self.state.started_at)),
            revision: today.updated_at,
            part: 0,
            after: None,
            before: self.counted(),
            added: 0,
            ..self.state
        };
        self.saved()
    }

    /// Rows of the source that have been seen.
    pub(super) fn counted(&self) -> u64 {
        self.state.kept + self.state.left_out
    }

    pub(super) fn kept(&self) -> u64 {
        self.state.kept
    }

    /// Whether it began from a good copy.
    pub(super) fn renews(&self) -> bool {
        self.state.whole_at < self.state.started_at
    }

    /// Whether so many rows are new that the publisher must have replaced the table. The rows
    /// that were there before are then gone.
    pub(super) fn replaced(&self) -> bool {
        self.state.since.is_some() && self.state.added > self.state.before / 3 + 1000
    }

    /// Adds a page. An empty one means that its part has ended.
    pub(super) fn add(mut self, order: &Order, page: &[u8]) -> Result<Self> {
        let rows: Vec<&RawValue> = serde_json::from_slice(page).map_err(|_| unexpected())?;
        let part = order.parts.get(self.state.part).ok_or_else(|| Error::internal("no part"))?;
        let mut state = self.state.clone();
        let tx = self.connection.transaction()?;
        let writer = Writer::new(&tx, part, order.stored());
        for row in &rows {
            let row = serde_json::from_str(row.get()).map_err(|_| unexpected())?;
            state.after = Some(writer.put(&row, &mut state)?);
        }
        if rows.is_empty() {
            state.part += 1;
            state.after = None;
        }
        state.sha256 = sha256(format!("{}{}", state.sha256, sha256(page)));
        save(&tx, &state)?;
        tx.commit()?;
        self.state = state;
        Ok(self)
    }

    /// Prepares the copy for its readers and says where it is. What cannot be finished is thrown
    /// away, because it would fail again in the same way.
    pub(super) fn finish(self, order: &Order, expected: Option<u64>) -> Result<PathBuf> {
        let path = self.path.clone();
        match self.complete(order, expected) {
            Ok(()) => Ok(path),
            Err(error) => erase(&path).and(Err(error)),
        }
    }

    fn complete(self, order: &Order, expected: Option<u64>) -> Result<()> {
        let state = &self.state;
        self.connection.execute_batch(&by_row())?;
        for column in &order.index {
            self.connection.execute_batch(&format!(
                "CREATE INDEX IF NOT EXISTS {} ON data ({})",
                quote(&format!("by_{column}")),
                quote(column)
            ))?;
        }
        self.connection.execute_batch("DROP TABLE IF EXISTS words")?;
        if !order.words.is_empty() {
            let columns: Vec<String> = order.words.iter().map(|name| quote(name)).collect();
            self.connection.execute_batch(&format!(
                "CREATE VIRTUAL TABLE words USING fts5({}, content='data', detail='column',
                    tokenize='unicode61 remove_diacritics 2');
                 INSERT INTO words(words) VALUES ('rebuild');",
                columns.join(", ")
            ))?;
        }
        let manifest = Manifest {
            dataset: order.dataset.clone(),
            name: order.name.clone(),
            generation: state.sha256.get(..16).unwrap_or_default().to_owned(),
            started_at: state.started_at,
            finished_at: Some(At::now()),
            source_updated_at: state.revision,
            columns: order.stored(),
            excluded: order.excluded.clone(),
            rows: state.kept,
            expected,
            sha256: state.sha256.clone(),
            sample: false,
        };
        let made = order.made(state.whole_at, state.left_out);
        self.connection.execute_batch("DELETE FROM about; DELETE FROM made; DROP TABLE state;")?;
        self.connection
            .execute("INSERT INTO about VALUES (?)", [serde_json::to_string(&manifest)?])?;
        self.connection.execute("INSERT INTO made VALUES (?)", [serde_json::to_string(&made)?])?;
        self.connection.execute_batch(
            "PRAGMA optimize = 0x10002; PRAGMA synchronous = FULL; PRAGMA journal_mode = DELETE;",
        )?;
        Ok(self.connection.close().map_err(|(_, error)| error)?)
    }

    pub(super) fn discard(self) -> Result<()> {
        let path = self.path.clone();
        drop(self);
        erase(&path)
    }
}

/// Writes the rows of one page.
struct Writer<'a> {
    tx: &'a Transaction<'a>,
    part: &'a Part,
    columns: Vec<(String, Kind)>,
    insert: String,
}

impl<'a> Writer<'a> {
    fn new(tx: &'a Transaction<'a>, part: &'a Part, columns: Vec<(String, Kind)>) -> Self {
        let names: Vec<String> = columns.iter().map(|(name, _)| quote(name)).collect();
        let slots = vec!["?"; names.len()].join(",");
        let insert = format!("INSERT INTO data ({}) VALUES ({slots})", names.join(","));
        Self { tx, part, columns, insert }
    }

    /// Keeps a row, or only its identifier when it must have named a company and does not.
    /// Returns the identifier.
    fn put(&self, row: &Map<String, Value>, state: &mut State) -> Result<String> {
        let id = row.get(ID).and_then(Value::as_str).ok_or_else(unexpected)?;
        if state.since.is_some() {
            let gone =
                |sql| -> Result<u64> { Ok(self.tx.prepare_cached(sql)?.execute([id])? as u64) };
            let kept = gone("DELETE FROM data WHERE \":id\" = ?")?;
            let left = gone("DELETE FROM left_out WHERE id = ?")?;
            state.kept -= kept;
            state.left_out -= left;
            state.added += u64::from(kept + left == 0);
        }
        if self.part.company.as_ref().is_none_or(|column| names_company(row.get(column))) {
            let values = self.columns.iter().map(|(name, _)| stored(row.get(name)));
            self.tx.prepare_cached(&self.insert)?.execute(params_from_iter(values))?;
            state.kept += 1;
        } else {
            self.tx.prepare_cached("INSERT INTO left_out VALUES (?)")?.execute([id])?;
            state.left_out += 1;
        }
        Ok(id.to_owned())
    }
}

fn names_company(value: Option<&Value>) -> bool {
    match value {
        Some(Value::String(text)) => nit::company(text).is_some(),
        Some(Value::Number(number)) => nit::company(&number.to_string()).is_some(),
        _ => false,
    }
}

fn save(tx: &Transaction<'_>, state: &State) -> Result<()> {
    tx.execute("DELETE FROM state", [])?;
    tx.execute("INSERT INTO state VALUES (?)", [serde_json::to_string(state)?])?;
    Ok(())
}

fn by_row() -> String {
    format!("CREATE UNIQUE INDEX IF NOT EXISTS by_row ON data ({})", quote(ID))
}

fn connect(path: &Path) -> Result<Connection> {
    let connection = Connection::open(path)?;
    connection.execute_batch(
        "PRAGMA page_size = 8192; PRAGMA journal_mode = WAL; PRAGMA synchronous = NORMAL;
         PRAGMA cache_size = -128000;",
    )?;
    connection.set_prepared_statement_cache_capacity(8);
    Ok(connection)
}

fn place(root: &Path, order: &Order) -> Result<PathBuf> {
    Ok(file(root, &order.dataset)?.with_extension("copy.part"))
}

fn erase(path: &Path) -> Result<()> {
    for end in ["", "-wal", "-shm"] {
        let mut name = path.as_os_str().to_owned();
        name.push(end);
        match std::fs::remove_file(PathBuf::from(name)) {
            Err(error) if error.kind() != ErrorKind::NotFound => return Err(error.into()),
            _ => {}
        }
    }
    Ok(())
}

fn unexpected() -> Error {
    Error::unavailable("SOURCE_FORMAT_CHANGED", "La fuente respondió en un formato inesperado.")
}
