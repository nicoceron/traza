//! A run does the steps of one approved plan. What a step found stays even when the run is
//! cancelled, and a step that failed can be asked for again without repeating the others.

pub mod turn;
pub mod work;

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use traza_db::{Key, Tx};
use traza_kit::{At, Digest, Error, Result, canonical, choice};

use crate::{
    capability::Capability,
    plan::Budget,
    store::{self, Action, READ, RUN, event, once, scope},
};

/// Times a step is tried before it counts as failed.
pub const ATTEMPTS: i64 = 3;
/// Events shown with a run.
const EVENTS: i64 = 50;

choice! {
    pub enum State {
        Queued = "queued" => "Por empezar",
        Running = "running" => "En curso",
        Succeeded = "succeeded" => "Terminada",
        Partial = "partial" => "Terminada con vacíos",
        Failed = "failed" => "Sin resultados",
        Cancelled = "cancelled" => "Cancelada",
    }
}

impl State {
    pub const fn active(self) -> bool {
        matches!(self, Self::Queued | Self::Running)
    }
}

choice! {
    pub enum StepState {
        Queued = "queued" => "En espera",
        Running = "running" => "Consultando",
        Succeeded = "succeeded" => "Listo",
        Partial = "partial" => "Incompleto",
        Failed = "failed" => "Falló",
        Cancelled = "cancelled" => "Cancelado",
        Skipped = "skipped" => "No se hizo",
    }
}

impl StepState {
    /// Whether it left results.
    pub const fn answered(self) -> bool {
        matches!(self, Self::Succeeded | Self::Partial)
    }

    pub const fn pending(self) -> bool {
        matches!(self, Self::Queued | Self::Running)
    }
}

choice! {
    /// Who did a step. The second name comes from the program that did this before.
    pub enum Executor {
        Asked = "api_session" => "Lo pidió una persona",
        Alone = "p21_dagster" => "Traza, en segundo plano",
    }
}

choice! {
    pub enum Happened {
        Started = "run_started" => "Empezó",
        Claimed = "step_claimed" => "Empezó un paso",
        Completed = "step_completed" => "Terminó un paso",
        Skipped = "step_skipped" => "Se omitió un paso",
        Expired = "step_lease_expired" => "Un paso se interrumpió",
        Cancelled = "cancel_requested" => "Se canceló",
        Resumed = "run_resumed" => "Se retomó",
        Attached = "evidence_attached" => "Se llevaron resultados a un caso",
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Progress {
    pub step_id: String,
    pub ordinal: i64,
    pub capability_id: Capability,
    pub title: String,
    pub state: StepState,
    pub depends_on: Vec<String>,
    pub generation: i64,
    pub attempts: i64,
    pub lease_until: Option<At>,
    pub lease_expired: bool,
    pub heartbeat_at: Option<At>,
    pub started_at: Option<At>,
    pub completed_at: Option<At>,
    pub error_code: Option<String>,
    pub observation_count: i64,
    pub result_sha256: Option<String>,
    pub source_calls: i64,
    pub cost_units: i64,
    pub rows_read: i64,
    pub bytes_read: i64,
    pub executor: Option<Executor>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Entry {
    pub sequence: i64,
    pub event_type: Happened,
    pub step_id: Option<String>,
    pub actor_id: String,
    pub at: At,
    pub detail: Map<String, Value>,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct Usage {
    pub source_calls: i64,
    pub cost_units: i64,
    pub rows_read: i64,
    pub bytes_read: i64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Run {
    pub run_id: String,
    pub investigation_id: String,
    pub tenant_id: String,
    pub plan_version: i64,
    pub plan_sha256: String,
    pub state: State,
    /// Changes only when a person orders something.
    pub control_version: i64,
    pub version: i64,
    pub cancel_requested: bool,
    pub created_by: String,
    pub created_at: At,
    pub updated_at: At,
    pub budget: Budget,
    pub used: Usage,
    pub steps: Vec<Progress>,
    pub events: Vec<Entry>,
    pub observation_count: i64,
}

impl Run {
    pub fn step(&self, id: &str) -> Option<&Progress> {
        self.steps.iter().find(|step| step.step_id == id)
    }
}

pub fn missing() -> Error {
    Error::missing("INVESTIGATION_RUN_NOT_FOUND", "Esa consulta no existe o no tienes acceso.")
}

fn progress(tx: &Tx, run: &str) -> Result<Vec<Progress>> {
    let now = tx.now();
    let rows = tx.all(
        "SELECT step_id, ordinal, capability_id, title, state, depends_on_json, generation,
            attempts, lease_until, heartbeat_at, started_at, completed_at, error_code,
            observation_count, result_sha256, source_calls, cost_units, rows_read, bytes_read,
            executor
         FROM investigation_step WHERE tenant_id = ? AND run_id = ? ORDER BY ordinal",
        (tx.tenant()?, run),
        |row| {
            let (state, until) = (row.get(4)?, row.get::<_, Option<At>>(8)?);
            let step = Progress {
                step_id: row.get(0)?,
                ordinal: row.get(1)?,
                capability_id: row.get(2)?,
                title: row.get(3)?,
                state,
                depends_on: Vec::new(),
                generation: row.get(6)?,
                attempts: row.get(7)?,
                lease_until: until,
                lease_expired: state == StepState::Running && until.is_some_and(|at| at <= now),
                heartbeat_at: row.get(9)?,
                started_at: row.get(10)?,
                completed_at: row.get(11)?,
                error_code: row.get(12)?,
                observation_count: row.get(13)?,
                result_sha256: row.get(14)?,
                source_calls: row.get(15)?,
                cost_units: row.get(16)?,
                rows_read: row.get(17)?,
                bytes_read: row.get(18)?,
                executor: row.get(19)?,
            };
            Ok((step, row.get::<_, String>(5)?))
        },
    )?;
    rows.into_iter()
        .map(|(step, needs)| Ok(Progress { depends_on: serde_json::from_str(&needs)?, ..step }))
        .collect()
}

fn entries(tx: &Tx, run: &str) -> Result<Vec<Entry>> {
    let rows = tx.all(
        "SELECT sequence, event_type, step_id, actor_id, at, detail_json FROM (
            SELECT * FROM investigation_event WHERE tenant_id = ? AND run_id = ?
            ORDER BY sequence DESC LIMIT ?) ORDER BY sequence",
        (tx.tenant()?, run, EVENTS),
        |row| {
            let entry = Entry {
                sequence: row.get(0)?,
                event_type: row.get(1)?,
                step_id: row.get(2)?,
                actor_id: row.get(3)?,
                at: row.get(4)?,
                detail: Map::new(),
            };
            Ok((entry, row.get::<_, String>(5)?))
        },
    )?;
    rows.into_iter()
        .map(|(entry, detail)| Ok(Entry { detail: serde_json::from_str(&detail)?, ..entry }))
        .collect()
}

pub fn get(tx: &Tx, id: &str) -> Result<Run> {
    let tenant = scope(tx, READ)?;
    let row = tx.one(
        "SELECT investigation_id, plan_version, plan_sha256, state, control_version, version,
            cancel_requested, created_by, created_at, updated_at, budget_json,
            (SELECT COUNT(*) FROM investigation_observation o
             WHERE o.tenant_id = r.tenant_id AND o.run_id = r.run_id)
         FROM investigation_run r WHERE tenant_id = ? AND run_id = ?",
        (tenant, id),
        |row| {
            let plan = (row.get::<_, String>(0)?, row.get::<_, i64>(1)?, row.get::<_, String>(2)?);
            let versions = (row.get::<_, i64>(4)?, row.get::<_, i64>(5)?, row.get::<_, bool>(6)?);
            let made = (row.get::<_, String>(7)?, row.get::<_, At>(8)?, row.get::<_, At>(9)?);
            let rest = (row.get::<_, String>(10)?, row.get::<_, i64>(11)?);
            Ok((plan, row.get::<_, State>(3)?, versions, made, rest))
        },
    )?;
    let (plan, state, versions, made, (budget, observation_count)) = row.ok_or_else(missing)?;
    let steps = progress(tx, id)?;
    let sum = |each: fn(&Progress) -> i64| steps.iter().map(each).sum();
    let used = Usage {
        source_calls: sum(|step| step.source_calls),
        cost_units: sum(|step| step.cost_units),
        rows_read: sum(|step| step.rows_read),
        bytes_read: sum(|step| step.bytes_read),
    };
    Ok(Run {
        run_id: id.into(),
        investigation_id: plan.0,
        tenant_id: tenant.into(),
        plan_version: plan.1,
        plan_sha256: plan.2,
        state,
        control_version: versions.0,
        version: versions.1,
        cancel_requested: versions.2,
        created_by: made.0,
        created_at: made.1,
        updated_at: made.2,
        budget: serde_json::from_str(&budget)?,
        used,
        steps,
        events: entries(tx, id)?,
        observation_count,
    })
}

/// Writes down something that happened. What was written never changes.
pub fn note(
    tx: &Tx,
    run: &str,
    what: Happened,
    step: Option<&str>,
    detail: &impl Serialize,
) -> Result<()> {
    let tenant = tx.tenant()?;
    let actor = tx.principal_id().unwrap_or("investigations");
    tx.run(
        "INSERT INTO investigation_event SELECT ?1, ?2, COALESCE(MAX(sequence), 0) + 1, ?3, ?4,
            ?5, ?6, ?7 FROM investigation_event WHERE tenant_id = ?1 AND run_id = ?2",
        (tenant, run, what, step, actor, tx.now(), canonical(detail)),
    )?;
    Ok(())
}

/// Saves the state that the steps add up to. Unfinished work never looks finished.
fn settle(tx: &Tx, run: &str, ordered: bool, cancel: Option<bool>) -> Result<()> {
    let steps = progress(tx, run)?;
    let cancelled = match cancel {
        Some(cancel) => cancel,
        None => tx.exists(
            "SELECT 1 FROM investigation_run
             WHERE tenant_id = ? AND run_id = ? AND cancel_requested = 1",
            (tx.tenant()?, run),
        )?,
    };
    let any = |state| steps.iter().any(|step| step.state == state);
    let all = |state| steps.iter().all(|step| step.state == state);
    let state = if any(StepState::Running) {
        State::Running
    } else if cancelled {
        State::Cancelled
    } else if any(StepState::Queued) {
        if all(StepState::Queued) { State::Queued } else { State::Running }
    } else if all(StepState::Succeeded) {
        State::Succeeded
    } else if steps.iter().any(|step| step.state.answered()) {
        State::Partial
    } else if all(StepState::Cancelled) {
        State::Cancelled
    } else {
        State::Failed
    };
    tx.run(
        "UPDATE investigation_run SET state = ?, cancel_requested = ?, version = version + 1,
            control_version = control_version + ?, updated_at = ? WHERE tenant_id = ? AND run_id = ?",
        (state, cancelled, i64::from(ordered), tx.now(), tx.tenant()?, run),
    )?;
    Ok(())
}

/// Fails while a run of the investigation goes on.
pub fn idle(tx: &Tx, investigation: &str) -> Result<()> {
    let active = tx.exists(
        "SELECT 1 FROM investigation_run WHERE tenant_id = ? AND investigation_id = ?
           AND state IN ('queued', 'running')",
        (tx.tenant()?, investigation),
    )?;
    if active {
        return Err(Error::conflict(
            "INVESTIGATION_RUN_ACTIVE",
            "Esta investigación se está haciendo ahora. Espera a que termine o cancélala.",
        ));
    }
    Ok(())
}

fn superseded() -> Error {
    Error::conflict(
        "INVESTIGATION_PLAN_SUPERSEDED",
        "Hay una versión más nueva del plan. Empieza esa.",
    )
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Start {
    pub plan_version: i64,
    pub plan_sha256: Digest,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Command {
    pub expected_control_version: i64,
}

pub fn start(tx: &Tx, key: &Key, id: &str, body: &Start) -> Result<Run> {
    let tenant = scope(tx, RUN)?;
    once(tx, key, Action::Start, id, body, || {
        let plan = store::plan(tx, id, Some(body.plan_version))?;
        if *plan.sha256 != *body.plan_sha256 {
            return Err(Error::conflict(
                "INVESTIGATION_PLAN_MISMATCH",
                "Ese no es el plan que se aprobó.",
            ));
        }
        if store::get(tx, id, None)?.latest_plan_version != plan.version {
            return Err(superseded());
        }
        idle(tx, id)?;
        let run = tx.id("run");
        let (person, now) = (tx.principal_id()?, tx.now());
        tx.run(
            "INSERT INTO investigation_run (tenant_id, run_id, investigation_id, plan_version,
                plan_sha256, budget_json, state, control_version, version, cancel_requested,
                created_by, created_at, updated_at)
             VALUES (?, ?, ?, ?, ?, ?, 'queued', 1, 1, 0, ?, ?, ?)",
            (
                tenant,
                &run,
                id,
                plan.version,
                &plan.sha256,
                canonical(&plan.plan.budget),
                person,
                now,
                now,
            ),
        )?;
        for step in &plan.plan.steps {
            tx.run(
                "INSERT INTO investigation_step (tenant_id, run_id, step_id, ordinal,
                    capability_id, title, parameters_json, depends_on_json, limits_json, state,
                    generation, attempts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', 1, 0)",
                (
                    tenant,
                    &run,
                    &step.step_id,
                    step.ordinal as i64,
                    step.capability_id,
                    &step.title,
                    canonical(&step.parameters),
                    canonical(&step.depends_on),
                    canonical(&step.limits),
                ),
            )?;
        }
        note(tx, &run, Happened::Started, None, &serde_json::json!({"plan": plan.version}))?;
        let event = event("run_started", id).meta("run_id", &run);
        tx.audit(event.meta("plan_version", plan.version).meta("plan_sha256", &plan.sha256))?;
        get(tx, &run)
    })
}

/// The run an order is about, unless somebody else ordered something first.
fn current(tx: &Tx, id: &str, body: &Command) -> Result<Run> {
    let run = get(tx, id)?;
    if run.control_version != body.expected_control_version {
        return Err(Error::conflict(
            "INVESTIGATION_RUN_CONFLICT",
            "Alguien canceló o retomó esta consulta mientras la tenías abierta. Ábrela de nuevo.",
        ));
    }
    Ok(run)
}

/// Stops the steps that had not begun. One that is being read may finish and its results stay.
pub fn cancel(tx: &Tx, key: &Key, id: &str, body: &Command) -> Result<Run> {
    let tenant = scope(tx, RUN)?;
    once(tx, key, Action::Cancel, id, body, || {
        let run = current(tx, id, body)?;
        if !run.state.active() {
            return Err(Error::invalid(
                "INVESTIGATION_RUN_FINISHED",
                "Esta consulta ya terminó. No hay nada que cancelar.",
            ));
        }
        tx.run(
            "UPDATE investigation_step SET state = 'cancelled', completed_at = ?,
                error_code = 'CANCELLED_BY_USER'
             WHERE tenant_id = ? AND run_id = ? AND state = 'queued'",
            (tx.now(), tenant, id),
        )?;
        note(tx, id, Happened::Cancelled, None, &Map::new())?;
        settle(tx, id, true, Some(true))?;
        tx.audit(event("run_cancelled", &run.investigation_id).meta("run_id", id))?;
        get(tx, id)
    })
}

/// Asks again for the steps that failed, were cancelled or were left out.
pub fn resume(tx: &Tx, key: &Key, id: &str, body: &Command) -> Result<Run> {
    let tenant = scope(tx, RUN)?;
    once(tx, key, Action::Resume, id, body, || {
        let run = current(tx, id, body)?;
        let nothing =
            || Error::invalid("INVESTIGATION_RESUME_INVALID", "No quedó ningún paso por repetir.");
        if run.state == State::Succeeded || run.state.active() {
            return Err(nothing());
        }
        idle(tx, &run.investigation_id)?;
        if store::get(tx, &run.investigation_id, None)?.latest_plan_version != run.plan_version {
            return Err(superseded());
        }
        let steps = tx.run(
            "UPDATE investigation_step SET state = 'queued', generation = generation + 1,
                attempts = 0, error_code = NULL, lease_token = NULL, lease_until = NULL,
                heartbeat_at = NULL, started_at = NULL, completed_at = NULL, operation_key = NULL,
                outcome_sha256 = NULL, result_sha256 = NULL, observation_count = 0
             WHERE tenant_id = ? AND run_id = ? AND state IN ('failed', 'cancelled', 'skipped')",
            (tenant, id),
        )?;
        if steps == 0 {
            return Err(nothing());
        }
        note(tx, id, Happened::Resumed, None, &serde_json::json!({"steps": steps}))?;
        settle(tx, id, true, Some(false))?;
        let event = event("run_resumed", &run.investigation_id);
        tx.audit(event.meta("run_id", id).meta("steps", steps))?;
        get(tx, id)
    })
}
