//! Does the steps of a run. A page that is closed does not stop them, and a program that closes
//! goes on where it was when it opens again.

use std::time::Duration;

use futures::future::join_all;
use traza_db::{Actor, Tx};
use traza_kit::{Error, Kind, Result, error::explain};
use traza_web::{App, Caller, Shared};

use super::{
    Executor, Run, State, get,
    turn::{self, Claim, Outcome},
};
use crate::{
    step,
    store::{RUN, scope},
};

const KIND: &str = "investigations";
/// Runs that this program does at the same time, and steps of each one.
const MOST: usize = 4;
const TOGETHER: usize = 3;

/// Asks the sources of one step. Whatever goes wrong is a reason of the step, never of the run.
async fn read(app: &App, actor: &Actor, claim: &Claim) -> Outcome {
    let limit = Duration::from_secs(claim.ask.limits.timeout_seconds.unsigned_abs());
    match tokio::time::timeout(limit, step::read(app, actor, claim)).await {
        Err(_) => Outcome::failed("STEP_TIMEOUT"),
        Ok(Ok(outcome)) => outcome,
        Ok(Err(error)) => {
            tracing::warn!(step = claim.step, code = error.code(), "step failed");
            Outcome::failed(code(&error))
        }
    }
}

/// The code of an error that people can understand, or one that says the source failed.
fn code(error: &Error) -> String {
    let known = error.kind() != Kind::Internal && explain(error.code()).is_some();
    if known { error.code().to_owned() } else { "SOURCE_READ_FAILED".to_owned() }
}

/// Does at most one step of a run, and says how the run is after it.
pub async fn execute(caller: &Caller, id: &str) -> Result<Run> {
    let claim = caller.write(|tx| turn::claim(tx, id, Executor::Asked))?;
    let Some(claim) = claim else { return caller.read(|tx| get(tx, id)) };
    let outcome = read(caller, &caller.actor, &claim).await;
    caller.write(|tx| turn::complete(tx, &claim, outcome))
}

/// Goes on with a run right away, instead of waiting for the next round.
pub fn soon(caller: &Caller, run: &Run) {
    if caller.cfg.jobs {
        start(&caller.app, &run.tenant_id, &run.run_id);
    }
}

fn start(app: &Shared, tenant: &str, run: &str) {
    let (going, tenant, id) = (app.clone(), tenant.to_owned(), run.to_owned());
    app.start(KIND, run, MOST, async move { drive(&going, &tenant, &id).await });
}

/// Goes on with every run that has steps left.
pub async fn rounds(app: Shared) -> Result<()> {
    let open: Vec<(String, String)> = app.db.read(&Actor::system(KIND), |tx| {
        tx.all(
            "SELECT tenant_id, run_id FROM investigation_run
             WHERE state IN ('queued', 'running') ORDER BY created_at",
            [],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
    })?;
    for (tenant, run) in open {
        if app.works(&tenant) {
            start(&app, &tenant, &run);
        }
    }
    Ok(())
}

/// Whoever started a run, if they may still ask for its steps.
fn creator(tx: &Tx, run: &str) -> Result<Option<String>> {
    let tenant = tx.tenant()?;
    let creator: Option<String> = tx.value(
        "SELECT created_by FROM investigation_run WHERE tenant_id = ? AND run_id = ?",
        (tenant, run),
    )?;
    let Some(creator) = creator else { return Ok(None) };
    let allowed = tx
        .member(&creator)
        .and_then(|_| tx.as_person(&creator, tenant))
        .and_then(|own| scope(&own, RUN).map(|_| ()));
    match allowed {
        Ok(()) => Ok(Some(creator)),
        Err(error) if error.kind() == Kind::Internal => Err(error),
        Err(_) => {
            turn::revoke(tx, run)?;
            Ok(None)
        }
    }
}

async fn drive(app: &Shared, tenant: &str, run: &str) -> Result<()> {
    let system = Actor::system(KIND).within(tenant);
    let Some(person) = app.db.write(&system, |tx| creator(tx, run))? else { return Ok(()) };
    let actor = Actor::person(&person, Some(tenant), &format!("investigations:{run}"));
    let workers = (0..TOGETHER).map(|_| steps(app, &actor, tenant, run));
    join_all(workers).await.into_iter().collect()
}

/// Does step after step until none is left that has what it needs.
async fn steps(app: &Shared, actor: &Actor, tenant: &str, run: &str) -> Result<()> {
    while app.works(tenant) {
        let claim = app.db.write(actor, |tx| turn::claim(tx, run, Executor::Alone))?;
        let Some(claim) = claim else { break };
        let outcome = read(app, actor, &claim).await;
        app.db.write(actor, |tx| turn::complete(tx, &claim, outcome))?;
    }
    Ok(())
}

/// Whether nobody is going on with a run that is not finished.
pub fn stopped(app: &App, run: &Run) -> bool {
    run.state == State::Queued && !app.cfg.jobs && !app.is_going(KIND, &run.run_id)
}
