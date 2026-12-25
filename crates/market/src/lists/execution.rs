//! The record of one check of a case: who asked for it, which version of the case it was about,
//! where it stands and what it used.

use serde::Serialize;
use traza_cases::{Cases, work::Revision};
use traza_db::{Event, Key, Tx};
use traza_kit::{At, Error, Result, choice, digest};
use traza_source::usage::{self, Attempt, Ending, Unit, Workflow};

choice! {
    pub enum Progress {
        Running = "running" => "En curso",
        Completed = "completed" => "Completa",
        Partial = "partial" => "Incompleta",
        Reused = "reused" => "Con copias guardadas",
        Refused = "refused" => "Sin cupo",
        Failed = "failed" => "Falló",
        Cancelled = "cancelled" => "Cancelada",
        Interrupted = "interrupted" => "Interrumpida",
    }
}

/// Where a check stands, as programs receive it.
#[derive(Debug, Clone, Serialize)]
pub struct Operation {
    pub schema_version: &'static str,
    pub operation_key_sha256: String,
    pub request_sha256: String,
    pub case_id: String,
    pub expected_revision: i64,
    pub state: Progress,
    pub lease_expires_at: Option<At>,
    pub lease_expired: bool,
    pub work_revision: Option<i64>,
    pub work_sha256: Option<String>,
    pub usage: Option<Attempt>,
}

/// The stored execution behind an operation.
pub(super) struct Execution {
    pub key_hash: String,
    pub principal_id: String,
    pub request_sha256: String,
    pub case_id: String,
    pub expected_revision: i64,
    pub work_sha256: String,
    pub sources: String,
    pub logical_key: String,
    pub lease_token: String,
    pub lease_until: String,
    pub state: Progress,
    pub attempt_id: Option<String>,
    pub result_revision: Option<i64>,
    pub result_sha256: Option<String>,
}

fn damaged() -> Error {
    Error::integrity(
        "SCREENING_RECEIPT_INVALID",
        "El registro guardado de esta consulta no es válido.",
    )
}

impl Execution {
    pub fn find(tx: &Tx, cases: &Cases, key: &Key, request: &str) -> Result<Option<Self>> {
        let found = tx.one(
            "SELECT key_hash, principal_id, request_sha256, case_id, expected_revision,
                    work_sha256, source_ids_json, logical_key, lease_token, lease_until, state,
                    attempt_id, result_revision, result_sha256
             FROM screening_execution WHERE tenant_id = ? AND key_hash = ?",
            (tx.tenant()?, digest(&key.as_str())),
            |row| {
                Ok(Self {
                    key_hash: row.get(0)?,
                    principal_id: row.get(1)?,
                    request_sha256: row.get(2)?,
                    case_id: row.get(3)?,
                    expected_revision: row.get(4)?,
                    work_sha256: row.get(5)?,
                    sources: row.get(6)?,
                    logical_key: row.get(7)?,
                    lease_token: row.get(8)?,
                    lease_until: row.get(9)?,
                    state: row.get(10)?,
                    attempt_id: row.get(11)?,
                    result_revision: row.get(12)?,
                    result_sha256: row.get(13)?,
                })
            },
        )?;
        let Some(found) = found else { return Ok(None) };
        if found.principal_id != tx.principal_id()? || found.request_sha256 != request {
            return Err(Error::conflict(
                "WORK_OPERATION_CONFLICT",
                "Esa clave ya se usó para otro cambio.",
            ));
        }
        let pinned = cases.get(tx, &found.case_id, Some(found.expected_revision))?;
        if *pinned.sha256 == *found.work_sha256 { Ok(Some(found)) } else { Err(damaged()) }
    }

    pub fn until(&self) -> Result<At> {
        At::parse(&self.lease_until).ok_or_else(damaged)
    }

    pub fn unit(&self, revision: Option<i64>) -> Unit<'_> {
        Unit {
            workflow: Workflow::Interactive,
            logical_key: &self.logical_key,
            resource_id: &self.case_id,
            case_id: &self.case_id,
            case_revision: Some(revision.unwrap_or(self.expected_revision)),
        }
    }

    pub fn publish(self, tx: &Tx, cases: &Cases) -> Result<Operation> {
        let usage: Option<Attempt> = match &self.attempt_id {
            Some(id) => Some(
                tx.doc(
                    "SELECT payload_json FROM usage_attempt WHERE tenant_id = ? AND attempt_id = ?",
                    (tx.tenant()?, id),
                )?
                .ok_or_else(damaged)?,
            ),
            None => None,
        };
        let bound = usage.as_ref().is_none_or(|attempt| {
            attempt.logical_key == self.logical_key
                && attempt.principal_id == self.principal_id
                && attempt.workflow == Workflow::Interactive
                && attempt.case_id == self.case_id
        });
        if let Some(revision) = self.result_revision {
            let work = cases.get(tx, &self.case_id, Some(revision))?;
            if self.result_sha256.as_deref() != Some(work.sha256.as_str()) {
                return Err(damaged());
            }
        }
        if !bound {
            return Err(damaged());
        }
        let until = self.until()?;
        let running = self.state == Progress::Running;
        Ok(Operation {
            schema_version: "screening-operation/1",
            operation_key_sha256: self.key_hash,
            request_sha256: self.request_sha256,
            case_id: self.case_id,
            expected_revision: self.expected_revision,
            state: self.state,
            lease_expires_at: running.then_some(until),
            lease_expired: running && until <= tx.now(),
            work_revision: self.result_revision,
            work_sha256: self.result_sha256,
            usage,
        })
    }

    pub fn audit(&self, tx: &Tx, state: &str, attempt: Option<&str>) -> Result<()> {
        let kind = format!("usage.interactive_screening_{state}");
        tx.audit(
            Event::new(&kind, "case:write", "case", &self.case_id)
                .reason("interactive_screening")
                .meta("operation_key_sha256", &self.key_hash)
                .meta("attempt_id", attempt),
        )?;
        Ok(())
    }

    /// Closes the execution and counts what it used. The stored receipt always names what was
    /// counted, so it cannot close without the ledger of units.
    pub fn close(&self, tx: &Tx, ending: &Ending<'_>, work: Option<&Revision>) -> Result<()> {
        let attempt = usage::record(tx, &self.unit(work.map(|work| work.revision)), ending)?;
        tx.run_one(
            "UPDATE screening_execution
             SET state = ?, attempt_id = ?, result_revision = ?, result_sha256 = ?
             WHERE tenant_id = ? AND key_hash = ? AND state = 'running' AND lease_token = ?",
            (
                ending.outcome,
                &attempt.attempt_id,
                work.map(|work| work.revision),
                work.map(|work| work.sha256.as_str()),
                tx.tenant()?,
                &self.key_hash,
                &self.lease_token,
            ),
            lost,
        )?;
        self.audit(tx, ending.outcome.as_str(), Some(&attempt.attempt_id))
    }
}

pub fn lost() -> Error {
    Error::conflict("SCREENING_LEASE_CONFLICT", "Otra persona cerró esta consulta.")
}
