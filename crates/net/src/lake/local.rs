//! Downloaded tables. Each one is its own SQLite file, replaced as a whole.

use std::{
    collections::HashMap,
    path::{Path, PathBuf},
    sync::Arc,
};

use parking_lot::Mutex;
use rusqlite::{
    Connection, OpenFlags, config::DbConfig, functions::FunctionFlags, types::ValueRef,
};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use traza_kit::{At, Error, Result, nit, sha256};

use super::{Evidence, Made, Rec, Rows, Select, query::quote};
use crate::http::Via;

/// How a column is stored.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    Text,
    Number,
    Date,
    Flag,
    /// Geometry and other objects, as JSON.
    Json,
}

impl Kind {
    /// From the portal's type name.
    pub fn of(name: &str) -> Self {
        match name.to_ascii_lowercase().as_str() {
            "number" | "money" | "percent" => Self::Number,
            "calendar date" | "calendar_date" | "date" | "fixed_timestamp" => Self::Date,
            "checkbox" => Self::Flag,
            "text" | "url" | "email" | "phone" => Self::Text,
            _ => Self::Json,
        }
    }

    pub(super) const fn as_str(self) -> &'static str {
        match self {
            Self::Text => "text",
            Self::Number => "number",
            Self::Date => "date",
            Self::Flag => "flag",
            Self::Json => "json",
        }
    }

    pub(super) fn parse(name: &str) -> Option<Self> {
        [Self::Text, Self::Number, Self::Date, Self::Flag, Self::Json]
            .into_iter()
            .find(|kind| kind.as_str() == name)
    }
}

/// What a downloaded table is and how it was obtained.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Manifest {
    pub dataset: String,
    pub name: String,
    pub generation: String,
    pub started_at: At,
    pub finished_at: Option<At>,
    pub source_updated_at: Option<At>,
    /// Name and type of each stored column.
    pub columns: Vec<(String, Kind)>,
    /// Columns left out, usually personal data.
    pub excluded: Vec<String>,
    pub rows: u64,
    /// Rows the source reported when the download started.
    pub expected: Option<u64>,
    /// Digest that covers every page in order.
    pub sha256: String,
    /// Example data that must never be mistaken for a real reading.
    pub sample: bool,
}

pub struct LocalTable {
    pub manifest: Manifest,
    /// Only for complete copies that keep themselves up to date.
    pub made: Option<Made>,
    path: PathBuf,
    connection: Mutex<Connection>,
    /// Connections of finished visits, kept for the next one.
    spare: Mutex<Vec<Connection>>,
}

impl LocalTable {
    fn open(path: &Path) -> Result<Self> {
        let (connection, manifest) = connect(path)?;
        Ok(Self {
            manifest,
            made: made(&connection)?,
            path: path.to_owned(),
            connection: Mutex::new(connection),
            spare: Mutex::default(),
        })
    }

    /// The file that holds the table.
    pub fn path(&self) -> &Path {
        &self.path
    }

    /// Visits every matching row in turn, however many there are, without copying them. The
    /// limit of the question does not apply. It reads on a connection of its own, so a long
    /// visit never holds back [`LocalTable::select`].
    pub fn walk(
        &self,
        select: &Select,
        mut visit: impl FnMut(&Visited<'_>) -> Result<()>,
    ) -> Result<()> {
        let mut all = select.clone();
        all.limit = u32::MAX;
        let (sql, values) = self.sql(&all);
        let spare = self.spare.lock().pop();
        let connection = spare.map_or_else(|| self.another(), Ok)?;
        {
            let mut statement =
                connection.prepare_cached(&sql).map_err(|error| self.refused(&error, &sql))?;
            let mut rows = statement.query(rusqlite::params_from_iter(values))?;
            while let Some(row) = rows.next()? {
                visit(&Visited(row))?;
            }
        }
        self.spare.lock().push(connection);
        Ok(())
    }

    /// The file may have been replaced or removed since this table was opened. Its old connection
    /// still reads the old copy, but a new one would read another table.
    fn another(&self) -> Result<Connection> {
        if self.path.exists() {
            let (connection, manifest) = connect(&self.path)?;
            if manifest.generation == self.manifest.generation {
                return Ok(connection);
            }
        }
        Err(replaced())
    }

    fn refused(&self, error: &rusqlite::Error, sql: &str) -> Error {
        tracing::error!(dataset = self.manifest.dataset, %error, sql, "local query refused");
        Error::unavailable("COLUMN_MISSING", "La tabla descargada no tiene una columna necesaria.")
    }

    fn sql(&self, select: &Select) -> (String, Vec<rusqlite::types::Value>) {
        let words = self.made.as_ref().map_or(&[][..], |made| &made.words);
        select.sql(&self.manifest.columns, words)
    }

    /// Whether this copy says the same as its source would. A complete copy has only some
    /// columns, and no rows of people, so a question about one of them goes to the source.
    pub fn answers(&self, select: &Select) -> bool {
        let Some(made) = &self.made else { return true };
        let has = |name: &&str| self.manifest.columns.iter().any(|(column, _)| column == name);
        let person = |(column, number): (&str, String)| {
            made.guarded.iter().any(|guarded| guarded == column) && nit::company(&number).is_none()
        };
        select.needs().iter().all(has) && !select.seeks().into_iter().any(person)
    }

    pub fn select(&self, select: &Select) -> Result<Rows> {
        let (sql, values) = self.sql(select);
        let connection = self.connection.lock();
        let mut statement =
            connection.prepare_cached(&sql).map_err(|error| self.refused(&error, &sql))?;
        let names: Vec<String> = statement.column_names().map(str::to_owned).collect();
        let rows = statement
            .query_map(rusqlite::params_from_iter(values), |row| {
                let mut out = Map::new();
                for (index, name) in names.iter().enumerate() {
                    if let Some(value) = json(row.get_ref(index)?) {
                        out.insert(name.clone(), value);
                    }
                }
                Ok(Rec::new(out))
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        let query = select.text();
        Ok(Rows {
            evidence: Evidence {
                dataset: self.manifest.dataset.clone(),
                url: format!("https://{}/d/{}", super::PORTAL, self.manifest.dataset),
                fetched_at: self.manifest.finished_at.unwrap_or(self.manifest.started_at),
                sha256: sha256(format!("{}|{query}", self.manifest.sha256)),
                query,
                rows: rows.len(),
                via: Via::Local,
                complete: rows.len() < select.limit as usize,
                companies: self.made.as_ref().is_some_and(|made| !made.guarded.is_empty()),
            },
            rows,
        })
    }
}

/// A newer copy took the place of the one that somebody was reading.
pub(super) fn replaced() -> Error {
    Error::unavailable(
        "TABLE_REPLACED",
        "La tabla se actualizó mientras la leíamos. Intenta de nuevo.",
    )
}

fn connect(path: &Path) -> Result<(Connection, Manifest)> {
    let connection = Connection::open_with_flags(
        path,
        OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )?;
    connection.execute_batch("PRAGMA mmap_size = 1073741824; PRAGMA cache_size = -64000;")?;
    // Otherwise a column the table does not have would come back as its own name.
    connection.set_db_config(DbConfig::SQLITE_DBCONFIG_DQS_DML, false)?;
    connection.create_scalar_function(
        "fold",
        1,
        FunctionFlags::SQLITE_UTF8 | FunctionFlags::SQLITE_DETERMINISTIC,
        |context| Ok(context.get::<Option<String>>(0)?.map(|text| traza_kit::text::fold(&text))),
    )?;
    super::company::teach(&connection)?;
    let manifest: String =
        connection.query_row("SELECT manifest FROM about", [], |row| row.get(0))?;
    Ok((connection, serde_json::from_str(&manifest)?))
}

fn made(connection: &Connection) -> Result<Option<Made>> {
    let known = "SELECT count(*) FROM sqlite_master WHERE name = 'made'";
    if connection.query_row(known, [], |row| row.get::<_, i64>(0))? == 0 {
        return Ok(None);
    }
    let made: String = connection.query_row("SELECT value FROM made", [], |row| row.get(0))?;
    Ok(Some(serde_json::from_str(&made)?))
}

/// One row during [`LocalTable::walk`], read in place by the position of each column.
pub struct Visited<'a>(&'a rusqlite::Row<'a>);

impl Visited<'_> {
    pub fn text(&self, index: usize) -> Option<&str> {
        match self.0.get_ref(index).ok()? {
            ValueRef::Text(text) => std::str::from_utf8(text).ok(),
            _ => None,
        }
    }

    pub fn number(&self, index: usize) -> Option<f64> {
        match self.0.get_ref(index).ok()? {
            ValueRef::Integer(number) => Some(number as f64),
            ValueRef::Real(number) => Some(number),
            _ => None,
        }
    }

    pub fn integer(&self, index: usize) -> Option<i64> {
        match self.0.get_ref(index).ok()? {
            ValueRef::Integer(number) => Some(number),
            _ => None,
        }
    }
}

/// Numbers travel as text, exactly as the portal sends them.
fn json(value: ValueRef<'_>) -> Option<Value> {
    match value {
        ValueRef::Null => None,
        ValueRef::Integer(number) => Some(Value::String(number.to_string())),
        ValueRef::Real(number) => Some(Value::String(number.to_string())),
        ValueRef::Text(text) => Some(Value::String(String::from_utf8_lossy(text).into_owned())),
        ValueRef::Blob(_) => None,
    }
}

/// Downloaded tables that are open.
pub(super) struct Shelf {
    root: PathBuf,
    open: Mutex<HashMap<String, Option<Arc<LocalTable>>>>,
}

impl Shelf {
    pub(super) fn new(root: PathBuf) -> Self {
        Self { root, open: Mutex::default() }
    }

    pub(super) fn get(&self, dataset: &str) -> Result<Option<Arc<LocalTable>>> {
        let mut open = self.open.lock();
        if let Some(table) = open.get(dataset) {
            return Ok(table.clone());
        }
        let path = file(&self.root, dataset)?;
        let table = if path.exists() {
            let table = LocalTable::open(&path).map_err(|error| {
                tracing::error!(%error, dataset, "a stored table cannot be opened");
                Error::unavailable(
                    "TABLE_DAMAGED",
                    "La copia guardada de esta tabla está dañada. Hay que descargarla de nuevo.",
                )
            })?;
            Some(Arc::new(table))
        } else {
            None
        };
        open.insert(dataset.into(), table.clone());
        Ok(table)
    }

    pub(super) fn forget(&self, dataset: &str) {
        self.open.lock().remove(dataset);
    }

    pub(super) fn all(&self) -> Result<Vec<Arc<LocalTable>>> {
        let Ok(entries) = std::fs::read_dir(&self.root) else { return Ok(Vec::new()) };
        let mut names: Vec<String> = entries
            .filter_map(|entry| entry.ok()?.file_name().into_string().ok())
            .filter_map(|name| name.strip_suffix(".sqlite").map(str::to_owned))
            .collect();
        names.sort();
        // One damaged table does not hide the others.
        Ok(names.iter().filter_map(|name| self.get(name).ok().flatten()).collect())
    }
}

pub(super) fn open(path: &Path) -> Result<LocalTable> {
    LocalTable::open(path)
}

pub(super) fn file(root: &Path, dataset: &str) -> Result<PathBuf> {
    let valid = !dataset.is_empty()
        && dataset.len() <= 80
        && dataset.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_'));
    if !valid {
        return Err(Error::invalid("DATASET_INVALID", "La fuente no existe."));
    }
    Ok(root.join(format!("{dataset}.sqlite")))
}

pub(super) fn remove(root: &Path, dataset: &str) -> Result<()> {
    match std::fs::remove_file(file(root, dataset)?) {
        Err(error) if error.kind() != std::io::ErrorKind::NotFound => Err(error.into()),
        _ => Ok(()),
    }
}

/// Removes the copies that nobody finished of the tables whose names begin with `prefix`.
pub(super) fn sweep(root: &Path, prefix: &str) -> Result<()> {
    let Ok(entries) = std::fs::read_dir(root) else { return Ok(()) };
    for entry in entries {
        let entry = entry?;
        let name = entry.file_name();
        if name.to_str().is_some_and(|name| name.starts_with(prefix) && name.ends_with(".part")) {
            std::fs::remove_file(entry.path())?;
        }
    }
    Ok(())
}

/// Writes a new copy of a table beside the current one.
pub struct Loader {
    manifest: Manifest,
    connection: Connection,
    partial: PathBuf,
}

impl Loader {
    pub(super) fn create(root: &Path, manifest: Manifest) -> Result<Self> {
        std::fs::create_dir_all(root)?;
        let partial =
            file(root, &manifest.dataset)?.with_extension(format!("{}.part", manifest.generation));
        let _ = std::fs::remove_file(&partial);
        let connection = Connection::open(&partial)?;
        connection.execute_batch(
            "PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF; PRAGMA page_size = 8192;",
        )?;
        let columns: Vec<String> = manifest
            .columns
            .iter()
            .map(|(name, kind)| format!("{} {}", quote(name), affinity(*kind)))
            .collect();
        connection.execute_batch(&format!(
            "CREATE TABLE data ({}); CREATE TABLE about (manifest TEXT NOT NULL);",
            columns.join(", ")
        ))?;
        Ok(Self { manifest, connection, partial })
    }

    pub fn manifest(&self) -> &Manifest {
        &self.manifest
    }

    /// Adds one page. `digest` identifies its exact bytes.
    pub fn append(&mut self, rows: &[Map<String, Value>], digest: &str) -> Result<()> {
        let names: Vec<String> =
            self.manifest.columns.iter().map(|(name, _)| quote(name)).collect();
        let slots = vec!["?"; names.len()].join(",");
        let tx = self.connection.transaction()?;
        {
            let mut insert = tx.prepare_cached(&format!(
                "INSERT INTO data ({}) VALUES ({slots})",
                names.join(",")
            ))?;
            for row in rows {
                let values = self.manifest.columns.iter().map(|(name, _)| stored(row.get(name)));
                insert.execute(rusqlite::params_from_iter(values))?;
            }
        }
        tx.commit()?;
        self.manifest.rows += rows.len() as u64;
        self.manifest.sha256 = sha256(format!("{}{digest}", self.manifest.sha256));
        Ok(())
    }

    /// Speeds up the questions the application asks about a table.
    pub fn index<S: AsRef<str>>(&self, columns: impl IntoIterator<Item = S>) -> Result<()> {
        for column in columns {
            let column = column.as_ref();
            if self.manifest.columns.iter().any(|(name, _)| name == column) {
                self.connection.execute_batch(&format!(
                    "CREATE INDEX IF NOT EXISTS {} ON data ({})",
                    quote(&format!("by_{column}")),
                    quote(column)
                ))?;
            }
        }
        Ok(())
    }

    /// Completes the copy where it was written and says where that is.
    pub(super) fn finish(mut self) -> Result<PathBuf> {
        self.manifest.finished_at = Some(At::now());
        self.connection
            .execute("INSERT INTO about VALUES (?)", [serde_json::to_string(&self.manifest)?])?;
        self.connection.execute_batch("PRAGMA optimize; PRAGMA synchronous = FULL;")?;
        self.connection.close().map_err(|(_, error)| error)?;
        Ok(self.partial)
    }

    /// Throws the unfinished copy away.
    pub fn discard(self) {
        let _ = self.connection.close();
        let _ = std::fs::remove_file(&self.partial);
    }
}

pub(super) fn affinity(kind: Kind) -> &'static str {
    if kind == Kind::Number { "NUMERIC" } else { "TEXT" }
}

pub(super) fn stored(value: Option<&Value>) -> rusqlite::types::Value {
    use rusqlite::types::Value as Sql;
    match value {
        None | Some(Value::Null) => Sql::Null,
        Some(Value::String(text)) => Sql::Text(text.clone()),
        Some(Value::Bool(flag)) => Sql::Text(flag.to_string()),
        Some(Value::Number(number)) => Sql::Text(number.to_string()),
        Some(object) => match object.get("url").and_then(Value::as_str) {
            Some(url) => Sql::Text(url.to_owned()),
            None => Sql::Text(object.to_string()),
        },
    }
}
