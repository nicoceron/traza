//! Questions in SQL over the complete tables of this installation, for whoever knows what they
//! want to compute. The engine lives in `traza_net::lake::sql`; here are the tables it may read,
//! who may ask, and the trace that every question leaves.

pub mod file;
pub mod ideas;
pub mod saved;
pub mod tables;

use std::{borrow::Cow, collections::BTreeMap, time::Duration};

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_cases::folder::{Proof, ProofKind};
use traza_db::{Event, Tx};
use traza_kit::{Check, Error, Result, Rule, Str, digest, rule};
use traza_net::{
    Lake,
    lake::sql::{self, Sort},
};
use traza_web::Caller;

use self::tables::Table;

pub const EXECUTE: &str = "query:execute";
pub type Sql = Str<1, 100_000>;

/// The most that one question may take from the computer, whatever it asks for.
const BYTES: usize = 100_000_000;
const MEMORY: u32 = 2048;

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    pub sql: Sql,
    /// Values by the name they have in the question.
    #[serde(default)]
    pub parameters: BTreeMap<String, Value>,
    #[serde(default)]
    pub limits: Limits,
}

#[derive(Debug, Clone, Copy, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Limits {
    pub max_rows: usize,
    pub max_result_bytes: usize,
    pub max_threads: u32,
    pub memory_limit_mb: u32,
    pub timeout_seconds: u64,
}

impl Default for Limits {
    fn default() -> Self {
        Self {
            max_rows: 1000,
            max_result_bytes: 5_000_000,
            max_threads: 2,
            memory_limit_mb: 1024,
            timeout_seconds: 15,
        }
    }
}

impl Check for Request {
    fn check(&self) -> Result<(), Rule> {
        let limits = &self.limits;
        rule!((1..=10_000).contains(&limits.max_rows), "QUERY_LIMIT_INVALID", "limits");
        rule!(limits.max_result_bytes >= 1024, "QUERY_LIMIT_INVALID", "limits");
        rule!((1..=4).contains(&limits.max_threads), "QUERY_LIMIT_INVALID", "limits");
        rule!(limits.memory_limit_mb >= 128, "QUERY_LIMIT_INVALID", "limits");
        rule!((1..=60).contains(&limits.timeout_seconds), "QUERY_LIMIT_INVALID", "limits");
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct Column {
    pub name: String,
    pub logical_type: Sort,
}

/// The digest of something, with the way it was made.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Hash {
    pub algorithm: Cow<'static, str>,
    pub hex_digest: String,
}

impl Hash {
    pub(crate) fn of(value: &impl Serialize) -> Self {
        Self { algorithm: "sha256".into(), hex_digest: digest(value) }
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct Answer {
    pub query_execution_id: String,
    pub query_hash: Hash,
    pub columns: Vec<Column>,
    pub rows: Vec<Vec<Value>>,
    pub row_count: usize,
    pub truncated: bool,
    pub result_hash: Hash,
    pub evidence: Vec<Proof>,
    pub duration_ms: u64,
    pub warnings: Vec<&'static str>,
}

/// Asks one question for a person. Both the ones that got an answer and the ones that did not
/// leave a trace, with the fingerprint of what was asked and not its text.
pub async fn execute(caller: &Caller, request: &Request) -> Result<Answer> {
    caller.require(EXECUTE)?;
    let tables = tables::all(caller.get::<Lake>())?;
    let limits = request.limits;
    let asked = Hash::of(&json!({
        "dialect": "sqlite",
        "sql": request.sql,
        "parameters": request.parameters,
        "max_rows": limits.max_rows,
    }));
    let found = sql::ask(sql::Question {
        sql: request.sql.to_string(),
        parameters: request.parameters.clone(),
        limits: sql::Limits {
            rows: limits.max_rows,
            bytes: limits.max_result_bytes.min(BYTES),
            memory: limits.memory_limit_mb.min(MEMORY),
            threads: limits.max_threads,
            time: Duration::from_secs(limits.timeout_seconds),
        },
        offers: tables.iter().map(Table::offer).collect(),
    })
    .await;
    match found {
        Ok(found) => caller.write(|tx| answered(tx, asked, found, &tables)),
        Err(error) => {
            caller.write(|tx| refused(tx, &asked, &error))?;
            Err(error)
        }
    }
}

fn answered(tx: &Tx, asked: Hash, found: sql::Answer, tables: &[Table]) -> Result<Answer> {
    let id = tx.id("query");
    let read: Vec<&Table> = found.tables.iter().map(|at| &tables[*at]).collect();
    let event = Event::new("query.answered", EXECUTE, "query_execution", &id)
        .meta("query_sha256", &asked.hex_digest)
        .meta("tables", read.iter().map(|table| table.dataset()).collect::<Vec<_>>())
        .meta("rows", found.rows.len())
        .meta("truncated", found.truncated);
    tx.audit(event)?;
    let names = found.columns.into_iter();
    let columns: Vec<Column> =
        names.map(|(name, sort)| Column { name, logical_type: sort }).collect();
    let mut evidence = vec![proof(&id, tx)?];
    for table in read {
        evidence.push(table.proof(&id)?);
    }
    Ok(Answer {
        result_hash: Hash::of(&json!({ "columns": columns, "rows": found.rows })),
        query_execution_id: id,
        query_hash: asked,
        row_count: found.rows.len(),
        truncated: found.truncated,
        evidence,
        duration_ms: u64::try_from(found.took.as_millis()).unwrap_or(u64::MAX),
        warnings: if found.truncated { vec!["RESULT_TRUNCATED"] } else { Vec::new() },
        columns,
        rows: found.rows,
    })
}

/// The question itself, as something that a report can cite.
fn proof(id: &str, tx: &Tx) -> Result<Proof> {
    Ok(Proof {
        evidence_id: Str::new(format!("evidence_{id}")).map_err(Error::internal)?,
        evidence_type: ProofKind::Query,
        object_id: id.into(),
        source_revision_id: None,
        label: "Consulta en SQL".into(),
        access_class: "authorized".into(),
        as_of: Some(tx.now()),
        uri: None,
    })
}

fn refused(tx: &Tx, asked: &Hash, error: &Error) -> Result<()> {
    let event = Event::new("query.refused", EXECUTE, "query_execution", &asked.hex_digest)
        .reason(error.code())
        .denied();
    tx.audit(event)?;
    Ok(())
}
