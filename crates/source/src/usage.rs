//! Units a workspace spends when Traza asks sources on its behalf.
//!
//! Work calls [`admit`] in the transaction that claims it and [`record`] in the one that
//! finishes it. Traza writes one transaction at a time, so counting what is left and reserving
//! it happen together and two runs never share the last unit.
//!
//! A unit is charged to whoever the transaction acts as. Work that runs later for someone
//! should act as that person (`Actor::person`), so their name and their quota apply.

use serde::{Deserialize, Serialize};
use traza_access::plan::{self, AGAIN, Compared};
use traza_db::{Actor, Event, Row, Tx, rusqlite, sealed};
use traza_kit::{At, Error, Month, Result, choice, digest, error::explain, fmt, time};
use traza_web::Req;

use crate::{budget, ledger};

/// Questions to sources and names of sources that one stored attempt has room for.
const CALLS: i64 = 2;
const NAMES: usize = 20;
const EXPIRED: &str = "RUN_LEASE_EXPIRED";

choice! {
    pub enum Workflow {
        Batch = "batch_refresh" => "Lote",
        Watch = "watch_refresh" => "Seguimiento",
        Interactive = "interactive_screening" => "Consulta desde un caso",
    }
}

choice! {
    pub enum Outcome {
        Completed = "completed" => "Completo",
        Partial = "partial" => "Incompleto",
        Failed = "failed" => "Falló",
        Cancelled = "cancelled" => "Cancelado",
        Interrupted = "interrupted" => "Interrumpido",
        Reused = "reused" => "Reutilizó una respuesta",
        Refused = "refused" => "Sin cupo",
    }
}

impl Outcome {
    /// Why a run ended this way when nobody left a code.
    pub const fn reason(self) -> Option<&'static str> {
        match self {
            Self::Partial => Some("Alguna fuente no respondió"),
            _ => None,
        }
    }
}

choice! {
    /// Who started a run.
    pub enum Initiator {
        Member = "member" => "Una persona",
        Account = "service_account" => "Una clave de acceso",
        Scheduler = "scheduler" => "Traza, según lo programado",
    }
}

/// Why something did not finish, for people who do not know its codes.
pub fn why(code: &str) -> Option<&'static str> {
    Some(match code {
        EXPIRED => "Empezó y no dijo cómo terminó",
        "LIVE_DATA_OFF" => "Las consultas en vivo estaban apagadas",
        budget::EXHAUSTED => "Se acabó el límite de consumo",
        "SOURCE_UNAVAILABLE" => "La fuente no respondió",
        "SOURCE_RESTING" | "SOURCE_BUSY" | "SOURCE_RATE_LIMITED" => "La fuente pidió esperar",
        code if code.starts_with("CAPABILITY_") => "La fuente estaba cerrada",
        code => explain(code)?.trim_end_matches('.'),
    })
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

impl Refusal {
    /// Why nothing started and what can be done, for whoever asked.
    pub fn told(&self) -> String {
        let next = Month::try_from(self.period.clone())
            .map(|month| time::date(month.ends().local_date()))
            .unwrap_or_else(|_| "próximo mes".into());
        if self.budget_id == budget::PLAN {
            return format!(
                "El plan incluye {} al mes y no queda más. {AGAIN} Vuelve a empezar el {next}.",
                fmt::count(
                    self.limit,
                    "empresa comparada con listas",
                    "empresas comparadas con listas"
                ),
            );
        }
        format!("El espacio ya usó su cupo de consultas. Pide más o espera al {next}.")
    }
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
    /// Sources that were really asked, or `None` when that is unknown. What is stored has room
    /// for two, so a run that asked more counts as two and still names them all in `sources`.
    pub source_calls: Option<i64>,
    pub sources: Vec<String>,
    pub error_code: Option<&'a str>,
}

/// Who a run is charged to. It comes from the identity that acts, never from the request.
pub(crate) struct Payer {
    principal: String,
    pub(crate) credential: Option<String>,
    initiator: String,
    trace: String,
}

impl Payer {
    pub(crate) fn of(tx: &Tx, workflow: Workflow) -> Result<Self> {
        let principal = tx.principal_id()?.to_owned();
        let account = tx.exists(
            "SELECT 1 FROM identity_service_account WHERE api_client_id = ? AND tenant_id = ?",
            (&principal, tx.tenant()?),
        )?;
        // A watch that nobody is waiting for was started by the schedule.
        let alone = workflow == Workflow::Watch && Req::current().is_none();
        let initiator = if principal == Actor::SYSTEM || alone {
            Initiator::Scheduler
        } else if account {
            Initiator::Account
        } else {
            Initiator::Member
        };
        Ok(Self {
            credential: account.then(|| principal.clone()),
            principal,
            initiator: initiator.as_str().into(),
            trace: tx.actor().trace.clone(),
        })
    }
}

/// A unit that was admitted and has not ended.
struct Held {
    workflow: Workflow,
    resource: String,
    case: String,
    revision: Option<i64>,
    until: At,
    by: Payer,
}

impl Held {
    fn find(tx: &Tx, key: &str) -> Result<Option<Self>> {
        tx.one(
            "SELECT workflow, resource_id, case_id, case_revision, expires_key, principal_id,
                credential_id, initiator, trace_id
             FROM usage_reservation WHERE tenant_id = ? AND logical_key = ?",
            (tx.tenant()?, key),
            Self::from_row,
        )
    }

    fn from_row(row: &Row) -> rusqlite::Result<Self> {
        Ok(Self {
            workflow: row.get(0)?,
            resource: row.get(1)?,
            case: row.get(2)?,
            revision: row.get(3)?,
            until: row.get(4)?,
            by: Payer {
                principal: row.get(5)?,
                credential: row.get(6)?,
                initiator: row.get(7)?,
                trace: row.get(8)?,
            },
        })
    }

    /// Ends a unit whose run never reported. How many sources it asked stays unknown.
    fn abandon(self, tx: &Tx, key: &str, outcome: Outcome, code: &str) -> Result<Attempt> {
        free(tx, key)?;
        let unit = Unit {
            workflow: self.workflow,
            logical_key: key,
            resource_id: &self.resource,
            case_id: &self.case,
            case_revision: self.revision,
        };
        let ending =
            Ending { outcome, source_calls: None, sources: Vec::new(), error_code: Some(code) };
        append(tx, &unit, ending, self.by, None)
    }
}

fn free(tx: &Tx, key: &str) -> Result<()> {
    tx.run(
        "DELETE FROM usage_reservation WHERE tenant_id = ? AND logical_key = ?",
        (tx.tenant()?, key),
    )?;
    Ok(())
}

/// Reserves one unit until `until`, or saves why it cannot run and returns the reason. The plan
/// of the workspace counts the company once a month, not each unit.
///
/// The refusal is already saved when it comes back, so keep the transaction and end the work
/// there: returning an error would erase the record of it. A unit that is still running answers
/// `USAGE_RESERVATION_ACTIVE`. One whose time passed is closed as interrupted and starts again.
pub fn admit(tx: &Tx, unit: &Unit, who: &Compared, until: At) -> Result<Option<Refusal>> {
    let key = unit.logical_key;
    if let Some(held) = Held::find(tx, key)? {
        if held.until > tx.now() {
            return Err(Error::conflict(
                "USAGE_RESERVATION_ACTIVE",
                "Esta consulta ya está en curso.",
            ));
        }
        held.abandon(tx, key, Outcome::Interrupted, EXPIRED)?;
    }
    let by = Payer::of(tx, unit.workflow)?;
    let budgets = budget::applicable(tx, by.credential.as_deref(), key)?;
    let refusal = match budget::refusal(&budgets, 1) {
        None => plan::compare(tx, who, key)?.map(|checks| budget::beyond_plan(tx, &checks, 1)),
        own => own,
    };
    if let Some(refusal) = refusal {
        let ending = Ending {
            outcome: Outcome::Refused,
            source_calls: Some(0),
            sources: Vec::new(),
            error_code: Some(&refusal.code),
        };
        let attempt = append(tx, unit, ending, by, Some(refusal.clone()))?;
        tx.audit(
            Event::new("usage.run_refused", "case:write", "usage_budget", &refusal.budget_id)
                .denied()
                .reason("usage_budget_exhausted")
                .meta("attempt_id", attempt.attempt_id)
                .meta("logical_key", key),
        )?;
        return Ok(Some(refusal));
    }
    tx.run(
        "INSERT INTO usage_reservation VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tx.tenant()?,
            key,
            unit.workflow,
            unit.resource_id,
            unit.case_id,
            unit.case_revision,
            by.principal,
            by.credential,
            by.initiator,
            by.trace,
            tx.now(),
            until,
        ),
    )?;
    Ok(None)
}

/// Saves how a unit ended. Only its first complete run costs a unit.
///
/// It is charged to whoever was admitted, even if someone else finishes it. A run that took
/// longer than what it reserved answers `USAGE_RESERVATION_EXPIRED` if others used up what was
/// left. Nothing else about a finished run stops it from being saved.
pub fn record(tx: &Tx, unit: &Unit, ending: &Ending) -> Result<Attempt> {
    let held = Held::find(tx, unit.logical_key)?;
    let live = held.as_ref().is_some_and(|held| held.until > tx.now());
    let by = match held {
        Some(held) => {
            free(tx, unit.logical_key)?;
            held.by
        }
        None => Payer::of(tx, unit.workflow)?,
    };
    if !live && ending.outcome == Outcome::Completed {
        fits(tx, &by, unit.logical_key)?;
    }
    let attempt = append(tx, unit, ending.clone(), by, None)?;
    ledger::note(tx, &attempt)?;
    Ok(attempt)
}

/// A run without a reservation can only be charged for units that nobody else took meanwhile.
fn fits(tx: &Tx, by: &Payer, key: &str) -> Result<()> {
    let mut budgets = budget::applicable(tx, by.credential.as_deref(), key)?;
    budgets.retain(|status| status.budget.metric == budget::Metric::Units);
    if budget::refusal(&budgets, 1).is_none() {
        return Ok(());
    }
    Err(Error::conflict(
        "USAGE_RESERVATION_EXPIRED",
        "Esta consulta tardó más de lo previsto y otra usó su cupo. Vuelve a intentarlo.",
    ))
}

/// Closes a unit that was admitted and will not report.
pub fn release(tx: &Tx, logical_key: &str, outcome: Outcome) -> Result<Option<Attempt>> {
    let Some(held) = Held::find(tx, logical_key)? else { return Ok(None) };
    let (outcome, code) = if held.until > tx.now() {
        (outcome, "RUN_CANCELLED")
    } else {
        (Outcome::Interrupted, EXPIRED)
    };
    held.abandon(tx, logical_key, outcome, code).map(Some)
}

/// Seals the next attempt of a unit. Only the first complete one is paid.
fn append(
    tx: &Tx,
    unit: &Unit,
    mut ending: Ending,
    by: Payer,
    refusal: Option<Refusal>,
) -> Result<Attempt> {
    let tenant = tx.tenant()?;
    if (ending.outcome == Outcome::Refused) != refusal.is_some() {
        return Err(Error::internal("only a limit refuses a run"));
    }
    ending.sources.sort();
    ending.sources.dedup();
    ending.sources.truncate(NAMES);
    let (last, billed) = tx
        .one(
            "SELECT COALESCE(MAX(attempt_number), 0), COALESCE(MAX(units), 0) FROM usage_attempt
             WHERE tenant_id = ? AND logical_key = ?",
            (tenant, unit.logical_key),
            |row| Ok((row.get::<_, i64>(0)?, row.get::<_, i64>(1)? > 0)),
        )?
        .unwrap_or_default();
    let complete = ending.outcome == Outcome::Completed;
    let number = last + 1;
    let mut attempt = Attempt {
        schema_version: "usage-attempt/1".into(),
        attempt_id: format!("attempt-{}", &digest(&(tenant, unit.logical_key, number))[..40]),
        tenant_id: tenant.into(),
        logical_key: unit.logical_key.into(),
        attempt_number: number,
        workflow: unit.workflow,
        resource_id: unit.resource_id.into(),
        case_id: unit.case_id.into(),
        case_revision: unit.case_revision,
        outcome: ending.outcome,
        units: i64::from(complete && !billed),
        already_billed: complete && billed,
        source_calls: asked(&ending),
        sources: ending.sources,
        principal_id: by.principal,
        initiator: by.initiator,
        credential_id: by.credential,
        trace_id: by.trace,
        error_code: ending.error_code.map(safe),
        refusal,
        period: Month::of(tx.now()).to_string(),
        occurred_at: tx.now(),
        sha256: String::new(),
    };
    let (payload, sha256) = sealed(&attempt, "sha256")?;
    attempt.sha256 = sha256;
    store(tx, &attempt, &payload)?;
    if matches!(attempt.outcome, Outcome::Failed | Outcome::Cancelled | Outcome::Interrupted) {
        plan::give_back(tx, &attempt.logical_key)?;
    }
    Ok(attempt)
}

/// How many sources a run asked, as it is stored. One that does not say it is counted by the
/// sources it names, and one that was cut off cannot prove how many it asked.
fn asked(ending: &Ending) -> Option<i64> {
    let named = match ending.outcome {
        Outcome::Completed | Outcome::Partial => ending.sources.len() as i64,
        Outcome::Reused | Outcome::Refused => 0,
        Outcome::Failed | Outcome::Cancelled | Outcome::Interrupted => return None,
    };
    Some(ending.source_calls.unwrap_or(named).clamp(0, CALLS))
}

fn store(tx: &Tx, attempt: &Attempt, payload: &str) -> Result<()> {
    tx.run(
        "INSERT INTO usage_attempt VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            &attempt.tenant_id,
            &attempt.attempt_id,
            &attempt.logical_key,
            attempt.attempt_number,
            attempt.workflow,
            attempt.outcome,
            attempt.units,
            &attempt.principal_id,
            &attempt.credential_id,
            &attempt.initiator,
            &attempt.period,
            attempt.occurred_at,
            &attempt.trace_id,
            &attempt.sha256,
            payload,
        ),
    )?;
    Ok(())
}

/// A code that can be stored. Anything else could carry text from outside.
fn safe(code: &str) -> String {
    let valid = (2..=120).contains(&code.len())
        && code.starts_with(|c: char| c.is_ascii_uppercase())
        && code.bytes().all(|b| b.is_ascii_uppercase() || b.is_ascii_digit() || b == b'_');
    if valid { code.into() } else { "RUN_FAILED".into() }
}
