//! One step at a time: who does it, what it found, and what happens when it is left halfway.

use std::collections::{HashMap, HashSet};

use chrono::TimeDelta;
use serde::Serialize;
use serde_json::json;
use traza_db::{Lease, Tx};
use traza_kit::{At, Error, Page, Result, choice, digest, rusqlite::Params};

use super::{
    ATTEMPTS, Executor, Happened, Progress, Run, StepState, get, missing, note, progress, settle,
};
use crate::{
    capability::{Capability, Limits},
    observe::{self, Draft, Kind, Observation, Owner},
    plan::{MAX_ROWS, Parameters},
    store::{READ, RUN, event, scope},
};

/// Longer than any step may take, so nobody takes one that may still finish.
const PATIENCE: TimeDelta = TimeDelta::minutes(5);

/// A step that somebody began.
#[derive(Debug, Clone)]
pub struct Claim {
    pub investigation: String,
    pub run: String,
    pub step: String,
    pub capability: Capability,
    pub parameters: Parameters,
    pub depends_on: Vec<String>,
    pub limits: Limits,
    ordinal: i64,
    generation: i64,
    attempt: i64,
    lease: Lease,
}

choice! {
    pub enum Ending {
        Succeeded = "succeeded" => "Listo",
        Partial = "partial" => "Incompleto",
        Failed = "failed" => "Falló",
    }
}

/// What a step found. Without results it failed.
#[derive(Debug, Clone, Serialize)]
pub struct Outcome {
    pub state: Ending,
    pub error_code: Option<String>,
    pub observations: Vec<Draft>,
    pub source_calls: i64,
    pub rows_read: i64,
    pub bytes_read: i64,
}

impl Outcome {
    /// `gap` says why the results are not everything there was.
    pub fn found(observations: Vec<Draft>, gap: Option<&str>) -> Self {
        Self {
            state: if gap.is_some() { Ending::Partial } else { Ending::Succeeded },
            error_code: gap.map(str::to_owned),
            observations,
            source_calls: 0,
            rows_read: 0,
            bytes_read: 0,
        }
    }

    pub fn failed(code: impl Into<String>) -> Self {
        Self {
            state: Ending::Failed,
            error_code: Some(code.into()),
            ..Self::found(Vec::new(), None)
        }
    }

    pub fn read(mut self, calls: usize, rows: usize, bytes: usize) -> Self {
        self.source_calls = calls as i64;
        self.rows_read = rows as i64;
        self.bytes_read = bytes as i64;
        self
    }
}

struct Held {
    lease: Option<Lease>,
    attempts: i64,
    step: String,
}

/// Frees the steps that were left halfway: this program closed, or the source never ended.
fn expire(tx: &Tx, run: &str, cancelled: bool) -> Result<bool> {
    let (tenant, now) = (tx.tenant()?, tx.now());
    let held = tx.all(
        "SELECT step_id, attempts, lease_token, lease_until FROM investigation_step
         WHERE tenant_id = ? AND run_id = ? AND state = 'running'",
        (tenant, run),
        |row| {
            let (token, until) = (row.get::<_, Option<String>>(2)?, row.get::<_, Option<At>>(3)?);
            let lease = token.zip(until).map(|(token, until)| Lease { token, until });
            Ok(Held { step: row.get(0)?, attempts: row.get(1)?, lease })
        },
    )?;
    let left = held.iter().filter(|held| !held.lease.as_ref().is_some_and(|l| l.live(now)));
    let mut changed = false;
    for Held { step, attempts, .. } in left {
        let (state, error) = if cancelled {
            (StepState::Cancelled, Some("CANCELLED_WHILE_INTERRUPTED"))
        } else if *attempts >= ATTEMPTS {
            (StepState::Failed, Some("ATTEMPT_LIMIT"))
        } else {
            (StepState::Queued, None)
        };
        let ended = (state != StepState::Queued).then_some(now);
        tx.run(
            "UPDATE investigation_step SET state = ?, error_code = ?, lease_token = NULL,
                lease_until = NULL, completed_at = ?
             WHERE tenant_id = ? AND run_id = ? AND step_id = ?",
            (state, error, ended, tenant, run, step),
        )?;
        let detail = json!({"attempt": attempts, "next_state": state});
        note(tx, run, Happened::Expired, Some(step), &detail)?;
        changed = true;
    }
    Ok(changed)
}

/// Takes the next step that has everything it needs. `None` when there is nothing to do now.
pub fn claim(tx: &Tx, run: &str, executor: Executor) -> Result<Option<Claim>> {
    let tenant = scope(tx, RUN)?;
    let row = tx.one(
        "SELECT investigation_id, state, cancel_requested FROM investigation_run
         WHERE tenant_id = ? AND run_id = ?",
        (tenant, run),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, super::State>(1)?, row.get(2)?)),
    )?;
    let (investigation, state, cancelled) = row.ok_or_else(missing)?;
    if !state.active() {
        return Ok(None);
    }
    let mut changed = expire(tx, run, cancelled)?;
    let mut taken = None;
    if !cancelled {
        let steps = progress(tx, run)?;
        let mut states: HashMap<&str, StepState> =
            steps.iter().map(|step| (step.step_id.as_str(), step.state)).collect();
        for step in steps.iter().filter(|step| step.state == StepState::Queued) {
            let needs: Vec<StepState> =
                step.depends_on.iter().filter_map(|id| states.get(id.as_str()).copied()).collect();
            if needs.iter().any(|state| state.pending()) {
                continue;
            }
            changed = true;
            if needs.iter().all(|state| state.answered()) {
                taken = Some(take(tx, &investigation, run, step, executor)?);
                break;
            }
            skip(tx, run, &step.step_id)?;
            states.insert(&step.step_id, StepState::Skipped);
        }
    }
    if changed {
        settle(tx, run, false, None)?;
    }
    Ok(taken)
}

fn skip(tx: &Tx, run: &str, step: &str) -> Result<()> {
    tx.run(
        "UPDATE investigation_step SET state = 'skipped', error_code = 'DEPENDENCY_UNAVAILABLE',
            completed_at = ? WHERE tenant_id = ? AND run_id = ? AND step_id = ?",
        (tx.now(), tx.tenant()?, run, step),
    )?;
    note(tx, run, Happened::Skipped, Some(step), &json!({}))
}

fn take(
    tx: &Tx,
    investigation: &str,
    run: &str,
    step: &Progress,
    executor: Executor,
) -> Result<Claim> {
    let (tenant, now, id) = (tx.tenant()?, tx.now(), step.step_id.as_str());
    let lease = Lease::new(tx, PATIENCE);
    tx.run(
        "UPDATE investigation_step SET state = 'running', attempts = attempts + 1,
            lease_token = ?1, lease_until = ?2, heartbeat_at = ?3,
            started_at = COALESCE(started_at, ?3), executor = ?4, operation_key = ?5
         WHERE tenant_id = ?6 AND run_id = ?7 AND step_id = ?8",
        (
            &lease.token,
            lease.until,
            now,
            executor,
            format!("investigation:{run}:{id}:{}", step.generation),
            tenant,
            run,
            id,
        ),
    )?;
    let attempt = step.attempts + 1;
    let detail = json!({"attempt": attempt, "executor": executor});
    note(tx, run, Happened::Claimed, Some(id), &detail)?;
    let (parameters, limits): (String, String) = tx
        .one(
            "SELECT parameters_json, limits_json FROM investigation_step
             WHERE tenant_id = ? AND run_id = ? AND step_id = ?",
            (tenant, run, id),
            |row| Ok((row.get(0)?, row.get(1)?)),
        )?
        .ok_or_else(missing)?;
    Ok(Claim {
        investigation: investigation.into(),
        run: run.into(),
        step: id.into(),
        capability: step.capability_id,
        parameters: serde_json::from_str(&parameters)?,
        depends_on: step.depends_on.clone(),
        limits: serde_json::from_str(&limits)?,
        ordinal: step.ordinal,
        generation: step.generation,
        attempt,
        lease,
    })
}

fn read(tx: &Tx, query: &str, params: impl Params) -> Result<Vec<(String, Observation)>> {
    let sql = format!(
        "SELECT sort_key, payload_json, sha256 FROM investigation_observation
         WHERE tenant_id = ?1 AND run_id = ?2 AND {query}"
    );
    let rows = tx.all(&sql, params, |row| {
        Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?, row.get::<_, String>(2)?))
    })?;
    rows.into_iter()
        .map(|(place, stored, sha)| Ok((place, Observation::open(&stored, &sha)?)))
        .collect()
}

/// Everything a run kept, in the order of its steps.
pub fn observations(tx: &Tx, run: &str, step: Option<&str>) -> Result<Vec<Observation>> {
    let every = "(?3 IS NULL OR step_id = ?3) ORDER BY sort_key";
    let rows = read(tx, every, (scope(tx, READ)?, run, step))?;
    Ok(rows.into_iter().map(|(_, value)| value).collect())
}

/// Part of what a run kept. The cursor is the place of the last result that was given.
pub fn page(
    tx: &Tx,
    run: &str,
    step: Option<&str>,
    cursor: &str,
    limit: usize,
) -> Result<Page<Observation>> {
    get(tx, run)?;
    let after = "(?3 IS NULL OR step_id = ?3) AND sort_key > ?4 ORDER BY sort_key LIMIT ?5";
    let mut rows = read(tx, after, (scope(tx, READ)?, run, step, cursor, limit as i64 + 1))?;
    let more = rows.len() > limit;
    rows.truncate(limit);
    let next_cursor = rows.last().filter(|_| more).map(|(place, _)| place.clone());
    Ok(Page { items: rows.into_iter().map(|(_, value)| value).collect(), next_cursor })
}

fn absent() -> Error {
    Error::missing("INVESTIGATION_OBSERVATION_NOT_FOUND", "Ese resultado no es de esta consulta.")
}

/// One result of a run.
pub fn observation(tx: &Tx, run: &str, id: &str) -> Result<Observation> {
    let found = read(tx, "observation_id = ?3", (scope(tx, READ)?, run, id))?.pop();
    found.map(|(_, value)| value).ok_or_else(absent)
}

/// The run that kept a result.
pub fn run_of(tx: &Tx, id: &str) -> Result<String> {
    let run = tx.value(
        "SELECT run_id FROM investigation_observation WHERE tenant_id = ? AND observation_id = ?",
        (scope(tx, READ)?, id),
    )?;
    run.ok_or_else(absent)
}

/// Fails when somebody else has the step, or it took so long that somebody may take it.
fn holds(tx: &Tx, claim: &Claim) -> Result<()> {
    let held = tx.exists(
        "SELECT 1 FROM investigation_step WHERE tenant_id = ? AND run_id = ? AND step_id = ?
           AND state = 'running' AND lease_token = ? AND generation = ? AND attempts = ?",
        (
            tx.tenant()?,
            &claim.run,
            &claim.step,
            &claim.lease.token,
            claim.generation,
            claim.attempt,
        ),
    )?;
    if !held {
        return Err(Error::conflict(
            "INVESTIGATION_LEASE_CONFLICT",
            "Este paso se detuvo o lo tomó otra persona.",
        ));
    }
    if claim.lease.until <= tx.now() {
        return Err(Error::conflict(
            "INVESTIGATION_LEASE_EXPIRED",
            "Este paso tardó demasiado y perdió su turno.",
        ));
    }
    Ok(())
}

/// Why the results of a step cannot be kept.
fn refusal(tx: &Tx, claim: &Claim, outcome: &Outcome) -> Result<Option<&'static str>> {
    let limits = &claim.limits;
    let found = &outcome.observations;
    if found.len() > limits.max_rows
        || outcome.source_calls > limits.max_source_calls
        || outcome.bytes_read > limits.max_bytes
    {
        return Ok(Some("STEP_BUDGET_EXCEEDED"));
    }
    let kept = observations(tx, &claim.run, None)?;
    if kept.len() + found.len() > MAX_ROWS {
        return Ok(Some("RUN_OBSERVATION_BUDGET_EXCEEDED"));
    }
    let ids: HashSet<&str> = kept.iter().map(|one| one.observation_id.as_str()).collect();
    if found.iter().flat_map(|draft| &draft.derived_from).any(|id| !ids.contains(id.as_str())) {
        return Err(Error::internal("a calculation cites a result of another run"));
    }
    // What the State publishes is never kept beside made-up rows.
    let all = kept.iter().map(|one| &one.draft).chain(found);
    let (invented, published): (Vec<_>, Vec<_>) =
        all.filter(|draft| tells(draft)).partition(|draft| draft.is_sample());
    Ok((!invented.is_empty() && !published.is_empty()).then_some("SAMPLE_MIXED"))
}

/// Whether a result can be made up. The figures of DANE and the comparisons are the same
/// everywhere, and a list that nobody could read says nothing.
fn tells(draft: &Draft) -> bool {
    !matches!(draft.kind, Kind::Survey | Kind::Indicator | Kind::Comparison)
        && draft.value("status") != Some("unavailable")
}

fn keep(tx: &Tx, claim: &Claim, drafts: Vec<Draft>) -> Result<Option<Vec<Observation>>> {
    let tenant = tx.tenant()?;
    let owner = Owner {
        tenant,
        investigation: &claim.investigation,
        run: &claim.run,
        step: &claim.step,
        capability: claim.capability,
        generation: claim.generation,
    };
    let sealed = drafts.into_iter().zip(1..);
    let sealed: Vec<(Observation, String)> = sealed
        .map(|(draft, ordinal)| Observation::seal(draft, &owner, ordinal, tx.now()))
        .collect::<Result<_>>()?;
    if sealed.iter().any(|(_, stored)| stored.len() > observe::MAX_BYTES) {
        return Ok(None);
    }
    for (value, stored) in &sealed {
        let sort = format!("{:02}{:06}{:04}", claim.ordinal, value.generation, value.ordinal);
        tx.run(
            "INSERT INTO investigation_observation VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tenant,
                &value.observation_id,
                &claim.run,
                &claim.step,
                sort,
                value.generation,
                value.ordinal as i64,
                value.kind,
                &value.sha256,
                stored,
            ),
        )?;
    }
    Ok(Some(sealed.into_iter().map(|(value, _)| value).collect()))
}

/// Saves what a step found and what it cost.
pub fn complete(tx: &Tx, claim: &Claim, outcome: Outcome) -> Result<Run> {
    let tenant = scope(tx, RUN)?;
    holds(tx, claim)?;
    let sha = digest(&outcome);
    let (mut state, mut error) = (outcome.state, outcome.error_code.clone());
    let mut values = Vec::new();
    if let Some(code) = refusal(tx, claim, &outcome)? {
        (state, error) = (Ending::Failed, Some(code.into()));
    } else {
        match keep(tx, claim, outcome.observations)? {
            Some(kept) => values = kept,
            None => (state, error) = (Ending::Failed, Some("OBSERVATION_TOO_LARGE".into())),
        }
    }
    if values.is_empty() && state != Ending::Failed {
        (state, error) = (Ending::Failed, Some("NO_OBSERVATIONS".into()));
    }
    let seals: Vec<&str> = values.iter().map(|value| value.sha256.as_str()).collect();
    let result = (!seals.is_empty()).then(|| digest(&seals));
    let spent = outcome.source_calls > 0 || !values.is_empty();
    let cost = if spent { claim.limits.cost_units } else { 0 };
    tx.run(
        "UPDATE investigation_step SET state = ?, error_code = ?, lease_token = NULL,
            lease_until = NULL, completed_at = ?, outcome_sha256 = ?, result_sha256 = ?,
            observation_count = ? WHERE tenant_id = ? AND run_id = ? AND step_id = ?",
        (
            state,
            &error,
            tx.now(),
            sha,
            &result,
            values.len() as i64,
            tenant,
            &claim.run,
            &claim.step,
        ),
    )?;
    tx.run(
        "UPDATE investigation_step SET source_calls = source_calls + ?,
            cost_units = cost_units + ?, rows_read = rows_read + ?, bytes_read = bytes_read + ?
         WHERE tenant_id = ? AND run_id = ? AND step_id = ?",
        (
            outcome.source_calls,
            cost,
            outcome.rows_read,
            outcome.bytes_read,
            tenant,
            &claim.run,
            &claim.step,
        ),
    )?;
    let detail = json!({
        "state": state,
        "observations": values.len(),
        "result_sha256": result,
        "error_code": error,
        "attempt": claim.attempt,
    });
    note(tx, &claim.run, Happened::Completed, Some(&claim.step), &detail)?;
    settle(tx, &claim.run, false, None)?;
    let event = event("step_completed", &claim.investigation).meta("run_id", &claim.run);
    tx.audit(event.meta("step_id", &claim.step).meta("state", state))?;
    get(tx, &claim.run)
}

/// Leaves the steps that had not begun without doing, because whoever started the run may not
/// ask for them any more.
pub fn revoke(tx: &Tx, run: &str) -> Result<()> {
    const REVOKED: &str = "RUN_AUTHORIZER_REVOKED";
    tx.run(
        "UPDATE investigation_step SET state = 'cancelled', error_code = ?, completed_at = ?
         WHERE tenant_id = ? AND run_id = ? AND state = 'queued'",
        (REVOKED, tx.now(), tx.tenant()?, run),
    )?;
    note(tx, run, Happened::Cancelled, None, &json!({"reason": REVOKED}))?;
    settle(tx, run, false, Some(true))
}
