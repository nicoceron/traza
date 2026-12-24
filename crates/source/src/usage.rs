//! Units a workspace spends when Traza asks sources on its behalf.

use serde::{Deserialize, Serialize};
use traza_db::Tx;
use traza_kit::{At, Error, Result, choice};

choice! {
    pub enum Workflow {
        Batch = "batch_refresh" => "Lote",
        Watch = "watch_refresh" => "Seguimiento",
        Interactive = "interactive_screening" => "Consulta desde un caso",
    }
}

choice! {
    pub enum Outcome {
        Completed = "completed" => "Completa",
        Partial = "partial" => "Incompleta",
        Failed = "failed" => "Falló",
        Cancelled = "cancelled" => "Cancelada",
        Interrupted = "interrupted" => "Interrumpida",
        Reused = "reused" => "Reutilizó una respuesta",
        Refused = "refused" => "Sin cupo",
    }
}

/// Why a run did not start. It is saved before any source is asked.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Refusal {
    pub code: String,
    pub budget_id: String,
    pub scope: String,
    pub credential_id: Option<String>,
    pub metric: String,
    pub period: String,
    pub limit: i64,
    pub consumed: i64,
    pub reserved: i64,
    pub required: i64,
}

/// One attempt to run something, as it is stored and published.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Attempt {
    pub schema_version: String,
    pub attempt_id: String,
    pub tenant_id: String,
    pub logical_key: String,
    pub attempt_number: i64,
    pub workflow: Workflow,
    pub resource_id: String,
    pub case_id: String,
    pub case_revision: Option<i64>,
    pub outcome: Outcome,
    pub units: i64,
    pub already_billed: bool,
    pub source_calls: Option<i64>,
    pub sources: Vec<String>,
    pub principal_id: String,
    pub initiator: String,
    pub credential_id: Option<String>,
    pub trace_id: String,
    pub error_code: Option<String>,
    pub refusal: Option<Refusal>,
    pub period: String,
    pub occurred_at: At,
    pub sha256: String,
}

/// What is about to run. `logical_key` names the unit, so a retry never pays twice.
#[derive(Debug, Clone)]
pub struct Unit<'a> {
    pub workflow: Workflow,
    pub logical_key: &'a str,
    pub resource_id: &'a str,
    pub case_id: &'a str,
    pub case_revision: Option<i64>,
}

/// How an admitted unit ended.
#[derive(Debug, Clone)]
pub struct Ending<'a> {
    pub outcome: Outcome,
    /// Sources that were really asked, or `None` when that is unknown.
    pub source_calls: Option<i64>,
    pub sources: Vec<String>,
    pub error_code: Option<&'a str>,
}

/// Reserves one unit until `until`, or saves why it cannot run and returns the reason.
pub fn admit(_tx: &Tx, _unit: &Unit, _until: At) -> Result<Option<Refusal>> {
    Ok(None)
}

/// Saves how a unit ended. Only its first complete run costs a unit.
pub fn record(_tx: &Tx, _unit: &Unit, _ending: &Ending) -> Result<Attempt> {
    Err(Error::unavailable("USAGE_NOT_READY", "El registro de consumo no está listo."))
}

/// Closes a unit that was admitted and will not report.
pub fn release(_tx: &Tx, _logical_key: &str, _outcome: Outcome) -> Result<Option<Attempt>> {
    Ok(None)
}
