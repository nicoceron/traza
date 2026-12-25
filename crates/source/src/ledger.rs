//! Results of batches and watches that people can open, with what each one cost.

use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use traza_cases::folder::VISIBLE;
use traza_db::Tx;
use traza_kit::{At, Page, Result, canonical};

use crate::usage::{Attempt, Outcome, Workflow};

/// How to read the entries, for programs that show them.
pub const POLICY: &str = "Una verificación completa y aceptada cuenta una unidad. Lo reutilizado, \
                          incompleto, fallido o cancelado cuenta cero. Las fuentes pagas están \
                          deshabilitadas.";

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Entry {
    pub operation_key: String,
    pub case_id: String,
    pub case_revision: i64,
    pub completed_at: At,
    pub units: i64,
    pub shared_reuse: bool,
    pub source_calls: i64,
    /// No paid source is enabled, so new entries cost nothing.
    pub source_cost: Decimal,
    pub cost_currency: String,
}

/// Adds a finished run of a batch or a watch. A retry of the same unit joins its entry.
pub(crate) fn note(tx: &Tx, attempt: &Attempt) -> Result<()> {
    let answered =
        matches!(attempt.outcome, Outcome::Completed | Outcome::Partial | Outcome::Reused);
    let (Some(revision), true) = (attempt.case_revision, answered) else { return Ok(()) };
    if attempt.workflow == Workflow::Interactive {
        return Ok(());
    }
    let mut entry = Entry {
        operation_key: attempt.logical_key.clone(),
        case_id: attempt.case_id.clone(),
        case_revision: revision,
        completed_at: attempt.occurred_at,
        units: attempt.units,
        shared_reuse: attempt.outcome == Outcome::Reused,
        source_calls: attempt.source_calls.unwrap_or(0),
        source_cost: Decimal::ZERO,
        cost_currency: "USD".into(),
    };
    let before: Option<Entry> = tx.doc(
        "SELECT payload_json FROM repeat_usage WHERE tenant_id = ? AND operation_key = ?",
        (tx.tenant()?, &entry.operation_key),
    )?;
    if let Some(before) = before {
        entry.units = entry.units.max(before.units);
        entry.source_calls += before.source_calls;
        entry.source_cost += before.source_cost;
    }
    tx.run(
        "INSERT INTO repeat_usage VALUES (?1, ?2, ?3)
         ON CONFLICT (tenant_id, operation_key) DO UPDATE SET payload_json = ?3",
        (tx.tenant()?, &entry.operation_key, canonical(&entry)),
    )?;
    Ok(())
}

/// Entries of the cases the person can open.
pub fn list(tx: &Tx, after: Option<&str>, limit: usize) -> Result<Page<Entry>> {
    tx.require("case:read")?;
    let mut items: Vec<Entry> = tx.docs(
        &format!(
            "SELECT u.payload_json FROM repeat_usage u
             WHERE u.tenant_id = ?1 AND u.operation_key > ?2 AND EXISTS (
                 SELECT 1 FROM cases_case c WHERE c.tenant_id = u.tenant_id
                   AND c.case_id = json_extract(u.payload_json, '$.case_id') AND {VISIBLE})
             ORDER BY u.operation_key LIMIT ?3"
        ),
        (tx.tenant()?, after.unwrap_or_default(), limit as i64 + 1),
    )?;
    let more = items.len() > limit;
    items.truncate(limit);
    let next_cursor = items.last().filter(|_| more).map(|last| last.operation_key.clone());
    Ok(Page { items, next_cursor })
}
