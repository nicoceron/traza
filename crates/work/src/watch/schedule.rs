//! Reads by itself every watch whose hour came, with the access of who answers for it and never
//! with more. Each hour has one record, so it is read once and people can see what became of it.

use futures::{StreamExt, stream};
use serde::Serialize;
use traza_cases::Cases;
use traza_db::{Actor, Event, Tx};
use traza_kit::{At, Error, Result, choice};
use traza_web::{App, Caller, Shared};

use super::{Row, Watch, row, run};
use crate::{
    lease::{self, Lease},
    refresh::Asked,
    store::{self, READ, WRITE},
};

/// Attempts at one hour before the watch waits for the next one.
const ATTEMPTS: i64 = 3;
/// Watches read at the same time, and those that each round takes from the queue.
const TOGETHER: usize = 4;
const ROUND: i64 = 100;

choice! {
    /// What became of one hour of a watch.
    pub enum State {
        Pending = "pending" => "Por empezar",
        Running = "running" => "En curso",
        Completed = "completed" => "Terminada",
        Cancelled = "cancelled" => "Cancelada",
        Failed = "failed" => "Falló",
    }
}

/// One hour of a watch.
#[derive(Debug, Clone, Serialize)]
pub struct Occurrence {
    pub tenant_id: String,
    pub dispatch_id: String,
    pub watch_id: String,
    pub case_id: String,
    pub title: String,
    pub state: State,
    pub created_by: String,
    pub owner_id: String,
    pub due_at: At,
    pub created_at: At,
    pub completed_at: Option<At>,
    pub attempt: i64,
    pub lease_until: Option<At>,
    /// Nobody changed the watch since this hour was recorded.
    pub configuration_current: bool,
    pub error_code: Option<String>,
}

/// One hour of a watch that the person may open.
pub fn occurrence(tx: &Tx, watch: Option<&str>, id: &str) -> Result<Occurrence> {
    let tenant = store::scope(tx, READ)?;
    let missing = || Error::missing("SCHEDULED_DISPATCH_NOT_FOUND", "Esa lectura no existe.");
    let of: Option<String> = tx.value(
        "SELECT watch_id FROM repeat_scheduled_dispatch WHERE tenant_id = ? AND dispatch_id = ?",
        (tenant, id),
    )?;
    let of = of.filter(|of| watch.is_none_or(|watch| watch == of)).ok_or_else(missing)?;
    let Row { watch, generation, .. } = row(tx, &of)?;
    tx.one(
        "SELECT state, created_by, owner_id, due_at, created_at, completed_at, attempt,
            lease_until, schedule_generation, error_code
         FROM repeat_scheduled_dispatch WHERE tenant_id = ? AND dispatch_id = ?",
        (tenant, id),
        |found| {
            Ok(Occurrence {
                tenant_id: watch.tenant_id.clone(),
                dispatch_id: id.to_owned(),
                watch_id: watch.watch_id.clone(),
                case_id: watch.content.case_id.to_string(),
                title: watch.content.title.to_string(),
                state: found.get(0)?,
                created_by: found.get(1)?,
                owner_id: found.get(2)?,
                due_at: found.get(3)?,
                created_at: found.get(4)?,
                completed_at: found.get(5)?,
                attempt: found.get(6)?,
                lease_until: found.get(7)?,
                configuration_current: found.get::<_, i64>(8)? == generation,
                error_code: found.get(9)?,
            })
        },
    )?
    .ok_or_else(missing)
}

/// Why a watch would not run by itself today, if somebody has to do something about it.
pub fn stopped(tx: &Tx, cases: &Cases, row: &Row) -> bool {
    allowed(tx, cases, row).is_err()
}

/// Both who saved a watch and who answers for it have to be able to do its work today.
fn allowed(tx: &Tx, cases: &Cases, row: &Row) -> Result<()> {
    let tenant = tx.tenant()?;
    let owner = row.watch.content.owner.as_str();
    for person in [row.authorizer.as_str(), owner] {
        tx.member(person)?;
        let own = tx.as_person(person, tenant)?;
        store::scope(&own, READ)?;
        store::scope(&own, WRITE)?;
        let work = cases.get(&own, &row.watch.content.case_id, None)?;
        Asked::of(&work)?.allowed(&own)?;
    }
    Ok(())
}

/// An hour that is being read.
struct Turn {
    id: String,
    watch: String,
    owner: String,
    attempt: i64,
}

/// Reads every watch that is due in every workspace.
pub async fn run(app: Shared) -> Result<()> {
    let system = Actor::system("watches");
    let tenants: Vec<String> = app.db.read(&system, |tx| {
        tx.values(
            "SELECT DISTINCT tenant_id FROM repeat_watch
             WHERE enabled = 1 AND cpdi_utc_deadline(next_due) <= ? ORDER BY tenant_id",
            [tx.now().stamp()],
        )
    })?;
    for tenant in tenants.iter().filter(|tenant| app.works(tenant)) {
        workspace(&app, tenant).await?;
    }
    Ok(())
}

/// Reads right away the watches that somebody just saved in a page, instead of in the next
/// round. A program that saves one through the API asks for its reading when it wants it.
pub fn soon(caller: &Caller, tenant: String) {
    if !caller.cfg.jobs {
        return;
    }
    let app = caller.app.clone();
    tokio::spawn(async move {
        if let Err(error) = workspace(&app, &tenant).await {
            tracing::warn!(code = error.code(), "watches not read");
        }
    });
}

async fn workspace(app: &Shared, tenant: &str) -> Result<()> {
    let mut after = String::new();
    loop {
        let due = due(app, tenant, &after)?;
        let Some(last) = due.last() else { return Ok(()) };
        after.clone_from(last);
        stream::iter(due)
            .for_each_concurrent(TOGETHER, |watch| async move {
                if let Err(error) = one(app, tenant, &watch).await {
                    tracing::warn!(watch, code = error.code(), "watch not read");
                }
            })
            .await;
    }
}

fn due(app: &App, tenant: &str, after: &str) -> Result<Vec<String>> {
    app.db.read(&Actor::system("watches"), |tx| {
        tx.values(
            "SELECT watch_id FROM repeat_watch WHERE tenant_id = ? AND watch_id > ?
               AND enabled = 1 AND cpdi_utc_deadline(next_due) <= ? ORDER BY watch_id LIMIT ?",
            (tenant, after, tx.now().stamp(), ROUND),
        )
    })
}

async fn one(app: &Shared, tenant: &str, watch: &str) -> Result<()> {
    let system = Actor::system("watches").within(tenant);
    let cases = app.get::<Cases>();
    let Some(turn) = app.db.write(&system, |tx| begin(tx, cases, watch))? else { return Ok(()) };
    let owner = Actor::person(&turn.owner, Some(tenant), &format!("watches:{}", turn.id));
    let read = run::go(app, &owner, &turn.watch).await;
    app.db.write(&system, |tx| end(tx, &turn, read.as_ref().err()))
}

fn event(name: &str, watch: &str, dispatch: &str) -> Event {
    Event::new(name, "internal:repeat_scheduler", "watch", watch)
        .reason("scheduled_watch_dispatch")
        .meta("dispatch_id", dispatch)
}

/// What a watch looks like to the program, which reads it as whoever saved it.
fn seen(tx: &Tx, cases: &Cases, id: &str) -> Result<Row> {
    let tenant = tx.tenant()?;
    let saved: Option<String> = tx.value(
        "SELECT COALESCE(created_by, payload_json ->> '$.owner') FROM repeat_watch
         WHERE tenant_id = ? AND watch_id = ?",
        (tenant, id),
    )?;
    let row = row(&tx.as_person(&saved.ok_or_else(store::missing)?, tenant)?, id)?;
    allowed(tx, cases, &row)?;
    Ok(row)
}

/// Cancels the hours of a watch that were waiting, except those of the terms it has today.
fn cancel(tx: &Tx, id: &str, but: Option<i64>, reason: &str) -> Result<()> {
    let open: Vec<String> = tx.values(
        "SELECT dispatch_id FROM repeat_scheduled_dispatch
         WHERE tenant_id = ? AND watch_id = ? AND state IN ('pending', 'running')
           AND schedule_generation IS NOT ?",
        (tx.tenant()?, id, but),
    )?;
    for dispatch in open {
        tx.run(
            "UPDATE repeat_scheduled_dispatch SET state = 'cancelled', completed_at = ?,
                lease_until = NULL, error_code = ? WHERE dispatch_id = ?",
            (tx.now(), reason, &dispatch),
        )?;
        tx.audit(event("scheduled_watch_cancelled", id, &dispatch).meta("reason", reason))?;
    }
    Ok(())
}

/// Records the hour of a watch and takes its turn, unless somebody has it already.
fn begin(tx: &Tx, cases: &Cases, id: &str) -> Result<Option<Turn>> {
    // Nobody reads for someone who left: the watch stays late until another person saves it.
    let Ok(Row { watch, authorizer, generation, .. }) = seen(tx, cases, id) else {
        cancel(tx, id, None, "WATCH_AUTHORIZER_REVOKED")?;
        return Ok(None);
    };
    cancel(tx, id, Some(generation), "WATCH_CONFIGURATION_CHANGED")?;
    if !watch.content.enabled || watch.next_due > tx.now() {
        return Ok(None);
    }
    let lease = Lease::new(tx);
    let owner = watch.content.owner.to_string();
    let Some((dispatch, attempt)) = take(tx, &watch, &authorizer, generation, &lease)? else {
        return Ok(None);
    };
    Ok(Some(Turn { id: dispatch, watch: watch.watch_id, owner, attempt }))
}

/// The record of this hour, new or left by a program that stopped.
fn take(
    tx: &Tx,
    watch: &Watch,
    authorizer: &str,
    generation: i64,
    lease: &Lease,
) -> Result<Option<(String, i64)>> {
    let (tenant, id) = (tx.tenant()?, &watch.watch_id);
    let known = tx.one(
        "SELECT dispatch_id, attempt, dagster_run_id, lease_until, state
         FROM repeat_scheduled_dispatch
         WHERE tenant_id = ? AND watch_id = ? AND due_at = ? AND schedule_generation = ?",
        (tenant, id, watch.next_due, generation),
        |row| {
            let held = (row.get::<_, Option<String>>(2)?, row.get::<_, Option<At>>(3)?);
            Ok((row.get::<_, String>(0)?, row.get::<_, i64>(1)?, held, row.get::<_, State>(4)?))
        },
    )?;
    let (dispatch, attempt) = match known {
        Some((_, _, (Some(token), Some(until)), State::Running))
            if (Lease { token: token.clone(), until }).live(tx.now()) =>
        {
            return Ok(None);
        }
        Some((dispatch, attempt, ..)) => (dispatch, (attempt + 1).min(ATTEMPTS)),
        None => {
            let dispatch = tx.id("dispatch");
            tx.run(
                "INSERT INTO repeat_scheduled_dispatch
                    (dispatch_id, tenant_id, watch_id, due_at, schedule_generation, created_by,
                     owner_id, state, created_at)
                 VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
                (
                    &dispatch,
                    tenant,
                    id,
                    watch.next_due,
                    generation,
                    authorizer,
                    &watch.content.owner,
                    tx.now(),
                ),
            )?;
            tx.audit(event("scheduled_watch_dispatched", id, &dispatch))?;
            (dispatch, 1)
        }
    };
    tx.run(
        "UPDATE repeat_scheduled_dispatch SET state = 'running', attempt = ?, dagster_run_id = ?,
            lease_until = ?, error_code = NULL, completed_at = NULL WHERE dispatch_id = ?",
        (attempt, &lease.token, lease.until, &dispatch),
    )?;
    Ok(Some((dispatch, attempt)))
}

/// Writes down how the turn ended. A watch that failed every attempt waits for its next hour
/// with the reason in sight.
fn end(tx: &Tx, turn: &Turn, error: Option<&Error>) -> Result<()> {
    let (tenant, watch) = (tx.tenant()?, &turn.watch);
    // A reading moves the watch to its next hour, whether or not the lists answered.
    let read: Option<Option<String>> = tx.one(
        "SELECT w.payload_json ->> '$.last_error' FROM repeat_watch w
         JOIN repeat_scheduled_dispatch d ON d.dispatch_id = ?
         WHERE w.tenant_id = ? AND w.watch_id = ? AND w.next_due <> d.due_at",
        (&turn.id, tenant, watch),
        |row| row.get(0),
    )?;
    let (state, code, attempt) = match (read, error) {
        (Some(last_error), _) => (State::Completed, last_error, turn.attempt),
        (None, Some(error)) => {
            if let (true, Ok(own)) = (turn.attempt >= ATTEMPTS, tx.as_person(&turn.owner, tenant)) {
                run::stuck(&own, watch, &lease::failure(error))?;
            }
            (State::Failed, Some("SCHEDULED_EXECUTION_FAILED".to_owned()), turn.attempt)
        }
        // Somebody else was reading it, so this attempt does not count.
        (None, None) => (State::Pending, None, turn.attempt - 1),
    };
    let ended = (state != State::Pending).then(|| tx.now());
    let closed = tx.run(
        "UPDATE repeat_scheduled_dispatch SET state = ?, error_code = ?, attempt = ?,
            lease_until = NULL, completed_at = ? WHERE dispatch_id = ? AND state = 'running'",
        (state, &code, attempt, ended, &turn.id),
    )?;
    if closed == 1 && ended.is_some() {
        let event = event("scheduled_watch_finished", watch, &turn.id)
            .meta("state", state)
            .meta("attempt", attempt)
            .meta("error_code", &code);
        tx.audit(event)?;
    }
    Ok(())
}
