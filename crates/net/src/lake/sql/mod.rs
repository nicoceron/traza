//! One question in SQL over the downloaded tables.
//!
//! A question sees one view for each table, with only the columns it is offered. SQLite tells
//! what a statement would touch while it prepares it, so each question is prepared twice: over
//! empty tables, to explain what is wrong with it, and over the files, where whatever is not one
//! of those views is refused again.

mod functions;
mod guard;

use std::{
    collections::BTreeMap,
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    },
    time::{Duration, Instant},
};

use parking_lot::Mutex;
use rusqlite::{
    Connection, OpenFlags, Statement, config::DbConfig, limits::Limit, types::ValueRef,
};
use serde::Serialize;
use serde_json::Value;
use tokio::sync::{Semaphore, SemaphorePermit};
use traza_kit::{Error, Result};
use url::Url;

use self::guard::{Names, Seen, explain};
use super::{Kind, LocalTable, query::quote};

pub use functions::functions;

/// Tables that one question may put together. SQLite opens no more files at once.
pub const TABLES: usize = 10;
/// Questions answered at the same time. Each one may keep a disk busy.
static TURNS: Semaphore = Semaphore::const_new(2);
/// How long a question waits for its turn.
const PATIENCE: Duration = Duration::from_secs(20);
/// Steps of SQLite between two looks at the clock.
const STEPS: i32 = 20_000;
/// Room that a question never takes from the disk while it sorts.
const ROOM: u64 = 2_000_000_000;
/// Largest whole number that a program in JavaScript reads without changing it.
const EXACT: u64 = 1 << 53;

/// A table that a question may read.
#[derive(Clone)]
pub struct Offer {
    /// How the question calls it. Its code in the portal works too.
    pub name: String,
    pub table: Arc<LocalTable>,
    pub columns: Vec<String>,
    /// Columns that exist and are not offered, each with its reason.
    pub closed: Vec<(String, &'static str)>,
    /// For a table that also has rows of people.
    pub companies: Option<Companies>,
}

/// What keeps people out of an offered table. Their rows do not appear, and a row that names
/// nobody, such as an open process, has its guarded columns empty.
#[derive(Clone)]
pub struct Companies {
    /// Column with the number that proves that a row is of a company.
    pub proof: String,
    pub guarded: Vec<String>,
}

impl Offer {
    fn names(&self) -> impl Iterator<Item = &str> {
        [self.name.as_str(), self.table.manifest.dataset.as_str()].into_iter()
    }

    fn kind(&self, column: &str) -> Kind {
        let found = self.table.manifest.columns.iter().find(|(name, _)| name == column);
        found.map_or(Kind::Text, |(_, kind)| *kind)
    }

    /// What its view shows of the table that `data` keeps.
    fn view(&self, data: &str) -> String {
        let Some(Companies { proof, guarded }) = &self.companies else {
            let columns: Vec<String> = self.columns.iter().map(|name| quote(name)).collect();
            return format!("SELECT {} FROM {data}", columns.join(", "));
        };
        let company = format!("{}({})", functions::COMPANY, quote(proof));
        let column = |name: &String| {
            let column = quote(name);
            if guarded.contains(name) {
                format!("CASE WHEN {company} THEN {column} END AS {column}")
            } else {
                column
            }
        };
        let columns: Vec<String> = self.columns.iter().map(column).collect();
        format!("SELECT {} FROM {data} WHERE {company} IS NOT 0", columns.join(", "))
    }
}

#[derive(Debug, Clone, Copy)]
pub struct Limits {
    pub rows: usize,
    pub bytes: usize,
    /// Megabytes to sort and to group. What does not fit goes to the disk.
    pub memory: u32,
    pub threads: u32,
    pub time: Duration,
}

pub struct Question {
    pub sql: String,
    /// Values by the name they have in the question, where they go after a colon.
    pub parameters: BTreeMap<String, Value>,
    pub limits: Limits,
    pub offers: Vec<Offer>,
}

/// What the values of a column are.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Sort {
    Integer,
    Number,
    Text,
    Date,
    Flag,
    Json,
    /// No row has a value.
    Empty,
}

#[derive(Debug)]
pub struct Answer {
    pub columns: Vec<(String, Sort)>,
    pub rows: Vec<Vec<Value>>,
    /// Whether there was more than the limits let through.
    pub truncated: bool,
    /// The tables that it read, by their place among the offered ones.
    pub tables: Vec<usize>,
    pub took: Duration,
}

/// The names of the values that a question leaves open, in the order it has them. It fails when
/// the question could not be asked at all.
pub async fn names(sql: String, offers: Vec<Offer>) -> Result<Vec<String>> {
    blocking(move || Ok(rehearse(&sql, &offers)?.names)).await
}

/// Answers a question, or says what is wrong with it. It stops if nobody waits for it any more.
pub async fn ask(question: Question) -> Result<Answer> {
    let question = Arc::new(question);
    let asked = Arc::clone(&question);
    let ready = blocking(move || {
        let ready = rehearse(&asked.sql, &asked.offers)?;
        fits(&ready.names, &asked.parameters)?;
        Ok(ready)
    })
    .await?;
    let turn = turn().await?;
    let gone = Gone(Arc::default());
    let watched = Arc::clone(&gone.0);
    blocking(move || {
        let _turn = turn;
        answer(&question, &ready, watched)
    })
    .await
}

async fn blocking<T: Send + 'static>(
    work: impl FnOnce() -> Result<T> + Send + 'static,
) -> Result<T> {
    tokio::task::spawn_blocking(work).await.map_err(Error::internal)?
}

async fn turn() -> Result<SemaphorePermit<'static>> {
    let turn = tokio::time::timeout(PATIENCE, TURNS.acquire()).await.map_err(|_| {
        Error::rate_limited(
            "QUERY_BUSY",
            "Hay otras consultas en marcha. Intenta de nuevo en un momento.",
        )
    })?;
    turn.map_err(Error::internal)
}

/// Tells the question that whoever asked left.
struct Gone(Arc<AtomicBool>);

impl Drop for Gone {
    fn drop(&mut self) {
        self.0.store(true, Ordering::Relaxed);
    }
}

/// What a question touches, once it is known to be good.
struct Ready {
    tables: Vec<usize>,
    columns: Vec<(String, Option<Kind>)>,
    names: Vec<String>,
}

/// Prepares the question over empty tables.
fn rehearse(sql: &str, offers: &[Offer]) -> Result<Ready> {
    let mut connection = Connection::open_in_memory()?;
    functions::add(&connection, 0)?;
    for offer in offers {
        let columns: Vec<String> = offer
            .columns
            .iter()
            .map(|name| format!("{} {}", quote(name), offer.kind(name).as_str()))
            .collect();
        for name in offer.names() {
            let table = format!("CREATE TEMP TABLE {} ({})", quote(name), columns.join(", "));
            connection.execute_batch(&table)?;
        }
    }
    let names = Arc::new(Names::new(offers, &connection)?);
    limit(&connection, 0, 1)?;
    let seen = Arc::new(Mutex::new(Seen::default()));
    connection.authorizer(Some(guard::watch(names, Arc::clone(&seen))))?;
    let statement =
        connection.prepare(sql).map_err(|e| explain(&e, sql, Some(&seen.lock()), offers))?;
    if !statement.readonly() || statement.is_explain() != 0 || statement.column_count() == 0 {
        return Err(guard::only_reads());
    }
    let names = open_values(&statement)?;
    let kind = |declared: Option<&str>| declared.and_then(Kind::parse);
    let columns = statement.columns();
    let columns = columns.map(|column| (column.name().to_owned(), kind(column.decl_type())));
    let columns = columns.collect();
    let tables: Vec<usize> = seen.lock().tables.iter().copied().collect();
    if tables.len() > TABLES {
        return Err(Error::policy(
            "QUERY_TABLES_TOO_MANY",
            format!("Una consulta lee hasta {TABLES} tablas a la vez."),
        ));
    }
    Ok(Ready { tables, columns, names })
}

fn open_values(statement: &Statement<'_>) -> Result<Vec<String>> {
    let mut names: Vec<String> = Vec::new();
    for at in 1..=statement.parameter_count() {
        match statement.parameter_name(at) {
            Some(name) if !name.starts_with('?') => {
                if !names.iter().any(|known| *known == name[1..]) {
                    names.push(name[1..].into());
                }
            }
            _ => {
                return Err(Error::policy(
                    "POSITIONAL_PARAMETER_FORBIDDEN",
                    "Dale un nombre a cada dato que cambia, como :departamento en lugar de ?.",
                ));
            }
        }
    }
    Ok(names)
}

/// Every value has its place in the question, and every place its value.
fn fits(names: &[String], given: &BTreeMap<String, Value>) -> Result<()> {
    let mismatch = |text: String| Err(Error::policy("PARAMETER_SET_MISMATCH", text));
    if let Some(name) = names.iter().find(|name| !given.contains_key(*name)) {
        return mismatch(format!("Falta el valor de :{name}."));
    }
    if let Some(name) = given.keys().find(|name| !names.contains(name)) {
        return mismatch(format!("La consulta no tiene ningún dato :{name}."));
    }
    if given.values().any(|value| value.is_array() || value.is_object()) {
        return Err(Error::policy(
            "PARAMETER_TYPE_FORBIDDEN",
            "Cada dato es un texto, un número, un sí o no, o queda vacío.",
        ));
    }
    Ok(())
}

/// What no question needs and could keep the program busy.
fn limit(connection: &Connection, bytes: usize, threads: u32) -> Result<()> {
    connection.set_db_config(DbConfig::SQLITE_DBCONFIG_DQS_DML, false)?;
    for (limit, value) in [
        (Limit::SQLITE_LIMIT_LENGTH, i32::try_from(bytes.max(1_000_000)).unwrap_or(i32::MAX)),
        (Limit::SQLITE_LIMIT_SQL_LENGTH, 500_000),
        (Limit::SQLITE_LIMIT_COLUMN, 500),
        (Limit::SQLITE_LIMIT_EXPR_DEPTH, 200),
        (Limit::SQLITE_LIMIT_COMPOUND_SELECT, 50),
        (Limit::SQLITE_LIMIT_LIKE_PATTERN_LENGTH, 1_000),
        (Limit::SQLITE_LIMIT_VARIABLE_NUMBER, 1_000),
        (Limit::SQLITE_LIMIT_WORKER_THREADS, threads.saturating_sub(1).min(8) as i32),
    ] {
        connection.set_limit(limit, value)?;
    }
    Ok(())
}

/// Why a question did not finish.
#[derive(Clone, Copy)]
enum Stopped {
    Time,
    Gone,
    Room,
}

/// Asks the question to the files.
fn answer(question: &Question, ready: &Ready, gone: Arc<AtomicBool>) -> Result<Answer> {
    let started = Instant::now();
    let Question { sql, limits, offers, .. } = question;
    let mut connection = open(question, ready)?;
    let names = Arc::new(Names::new(offers, &connection)?);
    limit(&connection, limits.bytes, limits.threads)?;
    connection.authorizer(Some(guard::hold(names)))?;
    let stopped = Arc::new(Mutex::new(None));
    connection.progress_handler(STEPS, Some(clock(started, *limits, gone, &stopped)))?;
    let read = read(&connection, question, ready).map_err(|error| match *stopped.lock() {
        Some(Stopped::Time) => Error::policy(
            "QUERY_TIMEOUT",
            format!(
                "La consulta no terminó en {} segundos. Pide menos filas o menos tablas a la vez.",
                limits.time.as_secs()
            ),
        ),
        Some(Stopped::Room) => guard::too_large(),
        Some(Stopped::Gone) => Error::policy("QUERY_CANCELLED", "La consulta se canceló."),
        None => explain(&error, sql, None, offers),
    });
    let (rows, truncated) = read?;
    let columns = ready.columns.iter().enumerate();
    let columns = columns.map(|(at, (name, kind))| (name.clone(), sort(*kind, &rows, at)));
    Ok(Answer {
        columns: columns.collect(),
        truncated,
        tables: ready.tables.clone(),
        took: started.elapsed(),
        rows,
    })
}

/// A connection with a view for each table that the question reads.
fn open(question: &Question, ready: &Ready) -> Result<Connection> {
    let flags = OpenFlags::SQLITE_OPEN_READ_WRITE
        | OpenFlags::SQLITE_OPEN_URI
        | OpenFlags::SQLITE_OPEN_NO_MUTEX;
    let connection = Connection::open_in_memory_with_flags(flags)?;
    let Limits { memory, threads, .. } = question.limits;
    // Kilobytes for the sorts and for the pages of each file, in equal parts.
    let share = u64::from(memory) * 1024 / (ready.tables.len() as u64 + 1);
    connection.execute_batch(&format!(
        "PRAGMA temp_store = FILE; PRAGMA trusted_schema = OFF; PRAGMA cache_size = -{share}; \
         PRAGMA threads = {};",
        threads.saturating_sub(1)
    ))?;
    functions::add(&connection, memory as usize * 1_000_000 / 32)?;
    for (order, at) in ready.tables.iter().enumerate() {
        let offer = &question.offers[*at];
        let file = format!("t{order}");
        connection.execute("ATTACH DATABASE ?1 AS ?2", [&address(&offer.table)?, &file])?;
        same(&connection, &file, &offer.table)?;
        connection.execute_batch(&format!(
            "PRAGMA {file}.cache_size = -{share}; PRAGMA {file}.mmap_size = 1073741824;"
        ))?;
        let view = offer.view(&format!("{file}.data"));
        for name in offer.names() {
            connection.execute_batch(&format!("CREATE TEMP VIEW {} AS {view}", quote(name)))?;
        }
    }
    Ok(connection)
}

/// Where the file of a table is, for reading only.
fn address(table: &LocalTable) -> Result<String> {
    let path = std::path::absolute(table.path())?;
    let mut url =
        Url::from_file_path(&path).map_err(|()| Error::internal("the folder has no address"))?;
    // Nobody changes a stored table. A new copy takes its place as another file.
    url.set_query(Some("mode=ro&immutable=1"));
    Ok(url.into())
}

/// The file may be another one since the table was opened.
fn same(connection: &Connection, file: &str, table: &LocalTable) -> Result<()> {
    let ask = format!("SELECT manifest ->> 'generation' FROM {file}.about");
    let generation: String = connection.query_row(&ask, [], |row| row.get(0))?;
    if generation == table.manifest.generation { Ok(()) } else { Err(super::local::replaced()) }
}

/// Says when a question must stop.
fn clock(
    started: Instant,
    limits: Limits,
    gone: Arc<AtomicBool>,
    stopped: &Arc<Mutex<Option<Stopped>>>,
) -> impl FnMut() -> bool + Send + 'static {
    let stopped = Arc::clone(stopped);
    let mut looked = started;
    move || {
        let now = Instant::now();
        let mut why = None;
        if gone.load(Ordering::Relaxed) {
            why = Some(Stopped::Gone);
        } else if now.duration_since(started) >= limits.time {
            why = Some(Stopped::Time);
        } else if now.duration_since(looked) >= Duration::from_secs(1) {
            looked = now;
            let free = fs4::available_space(std::env::temp_dir());
            why = free.is_ok_and(|free| free < ROOM).then_some(Stopped::Room);
        }
        if why.is_some() {
            *stopped.lock() = why;
        }
        why.is_some()
    }
}

type Read = (Vec<Vec<Value>>, bool);

fn read(connection: &Connection, question: &Question, ready: &Ready) -> rusqlite::Result<Read> {
    let mut statement = connection.prepare(&question.sql)?;
    for at in 1..=statement.parameter_count() {
        let name = statement.parameter_name(at).unwrap_or_default().get(1..).unwrap_or_default();
        let value = question.parameters.get(name).map_or(rusqlite::types::Value::Null, bound);
        statement.raw_bind_parameter(at, value)?;
    }
    let (mut out, mut size) = (Vec::new(), 2);
    let mut rows = statement.raw_query();
    while let Some(row) = rows.next()? {
        if out.len() == question.limits.rows {
            return Ok((out, true));
        }
        let values = (0..ready.columns.len()).map(|at| Ok(json(row.get_ref(at)?)));
        let values = Value::Array(values.collect::<rusqlite::Result<_>>()?);
        size += values.to_string().len() + 1;
        if size > question.limits.bytes {
            return Ok((out, true));
        }
        if let Value::Array(values) = values {
            out.push(values);
        }
    }
    Ok((out, false))
}

/// Yes and no are kept as the portal writes them.
fn bound(value: &Value) -> rusqlite::types::Value {
    match value {
        Value::Bool(flag) => flag.to_string().into(),
        Value::String(text) => text.clone().into(),
        Value::Number(number) => number
            .as_i64()
            .map(Into::into)
            .or_else(|| number.as_f64().map(Into::into))
            .unwrap_or(rusqlite::types::Value::Null),
        Value::Null | Value::Array(_) | Value::Object(_) => rusqlite::types::Value::Null,
    }
}

fn json(value: ValueRef<'_>) -> Value {
    match value {
        ValueRef::Null => Value::Null,
        ValueRef::Integer(number) if number.unsigned_abs() <= EXACT => number.into(),
        ValueRef::Integer(number) => number.to_string().into(),
        ValueRef::Real(number) if number.is_finite() => number.into(),
        ValueRef::Real(number) => number.to_string().into(),
        ValueRef::Text(text) => String::from_utf8_lossy(text).into(),
        ValueRef::Blob(bytes) => hex::encode(bytes).into(),
    }
}

/// What the table says its column is or, for anything else, what its values are.
fn sort(kind: Option<Kind>, rows: &[Vec<Value>], at: usize) -> Sort {
    match kind {
        Some(Kind::Text) => return Sort::Text,
        Some(Kind::Date) => return Sort::Date,
        Some(Kind::Flag) => return Sort::Flag,
        Some(Kind::Json) => return Sort::Json,
        Some(Kind::Number) | None => {}
    }
    let mut found = Sort::Empty;
    for value in rows.iter().map(|row| &row[at]) {
        let this = match value {
            Value::Null => continue,
            Value::Number(number) if number.is_f64() => Sort::Number,
            Value::Number(_) => Sort::Integer,
            Value::String(text) if moment(text) => Sort::Date,
            _ => return Sort::Text,
        };
        found = match (found, this) {
            (Sort::Empty, this) => this,
            (Sort::Integer | Sort::Number, Sort::Integer | Sort::Number) if found != this => {
                Sort::Number
            }
            _ if found == this => this,
            _ => return Sort::Text,
        };
    }
    found
}

/// Whether a text is a date as the portal writes them, such as the first of a group.
fn moment(text: &str) -> bool {
    text.len() == "2024-05-14T00:00:00.000".len()
        && chrono::NaiveDateTime::parse_from_str(text, "%Y-%m-%dT%H:%M:%S%.3f").is_ok()
}
