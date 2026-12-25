//! Batches that go on by themselves, with the access of whoever started them. The page can be
//! closed, and a program that stops goes on where it was when it opens again.

use std::{collections::HashSet, sync::Mutex, sync::PoisonError};

use traza_cases::Cases;
use traza_db::{Actor, Tx};
use traza_kit::{At, Kind, Result};
use traza_source::usage::Refusal;
use traza_web::{App, Shared};

use super::{
    get,
    run::{self, Claim, TOGETHER},
    saved,
};
use crate::store::{self, WRITE};

/// Batches that this program does at the same time.
const MOST: usize = 4;

/// Batches that this program is doing now.
#[derive(Default)]
pub struct Drivers(Mutex<HashSet<String>>);

impl Drivers {
    fn with<T>(&self, work: impl FnOnce(&mut HashSet<String>) -> T) -> T {
        work(&mut self.0.lock().unwrap_or_else(PoisonError::into_inner))
    }

    fn take(&self, batch: &str) -> bool {
        self.with(|doing| doing.len() < MOST && doing.insert(batch.to_owned()))
    }

    fn free(&self, batch: &str) {
        self.with(|doing| doing.remove(batch));
    }
}

/// The run of a batch that goes on by itself.
#[derive(Debug, Clone)]
pub struct Standing {
    pub asked_by: String,
    pub ended_at: Option<At>,
    /// Why it stopped before the last row.
    pub stopped_code: Option<String>,
}

pub fn standing(tx: &Tx, id: &str) -> Result<Option<Standing>> {
    tx.one(
        "SELECT asked_by, ended_at, stopped_code FROM work_batch_run
         WHERE tenant_id = ? AND batch_id = ?",
        (tx.tenant()?, id),
        |row| {
            Ok(Standing { asked_by: row.get(0)?, ended_at: row.get(1)?, stopped_code: row.get(2)? })
        },
    )
}

/// Leaves a batch going on by itself for whoever orders it.
pub fn begin(tx: &Tx, id: &str) -> Result<()> {
    let tenant = store::scope(tx, WRITE)?;
    get(tx, id)?;
    tx.run(
        "INSERT INTO work_batch_run VALUES (?1, ?2, ?3, ?4, NULL, NULL)
         ON CONFLICT (tenant_id, batch_id) DO UPDATE SET asked_by = ?3, asked_at = ?4,
            ended_at = NULL, stopped_code = NULL",
        (tenant, id, tx.principal_id()?, tx.now()),
    )?;
    tx.audit(store::event("batch_started", id))?;
    Ok(())
}

pub(super) fn close(tx: &Tx, id: &str, code: Option<&str>) -> Result<()> {
    tx.run(
        "UPDATE work_batch_run SET ended_at = ?, stopped_code = ?
         WHERE tenant_id = ? AND batch_id = ? AND ended_at IS NULL",
        (tx.now(), code, tx.tenant()?, id),
    )?;
    Ok(())
}

/// Goes on with a batch right away instead of waiting for the next round.
pub fn start(app: &Shared, tenant: &str, id: &str, person: &str) {
    if !app.get::<Drivers>().take(id) {
        return;
    }
    let (app, tenant) = (app.clone(), tenant.to_owned());
    let (id, person) = (id.to_owned(), person.to_owned());
    tokio::spawn(async move {
        if let Err(error) = drive(&app, &tenant, &id, &person).await {
            tracing::warn!(batch = id, code = error.code(), "batch stopped");
        }
        app.get::<Drivers>().free(&id);
    });
}

/// Goes on with every batch that somebody left working.
pub async fn run(app: Shared) -> Result<()> {
    let open: Vec<(String, String, String)> = app.db.read(&Actor::system("batches"), |tx| {
        tx.all(
            "SELECT tenant_id, batch_id, asked_by FROM work_batch_run WHERE ended_at IS NULL
             ORDER BY asked_at",
            [],
            |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
        )
    })?;
    for (tenant, id, person) in open {
        if app.works(&tenant) {
            start(&app, &tenant, &id, &person);
        }
    }
    Ok(())
}

async fn drive(app: &Shared, tenant: &str, id: &str, person: &str) -> Result<()> {
    let actor = Actor::person(person, Some(tenant), &format!("batches:{id}"));
    let workers = (0..TOGETHER).map(|_| rows(app, &actor, tenant, id));
    let mut stopped = None;
    for end in futures::future::join_all(workers).await {
        match end {
            Ok(refusal) => stopped = stopped.or(refusal.map(|refusal| refusal.code)),
            // Whoever started it lost their access, so nobody can go on in their name.
            Err(error) if matches!(error.kind(), Kind::Unauthorized | Kind::Forbidden) => {
                stopped = Some("BATCH_AUTHORIZER_REVOKED".into());
            }
            Err(error) => return Err(error),
        }
    }
    let system = Actor::system("batches").within(tenant);
    app.db.write(&system, |tx| {
        let over = tx.exists(
            "SELECT 1 FROM repeat_batch WHERE tenant_id = ? AND batch_id = ?
               AND payload_json ->> '$.state' NOT IN ('queued', 'running')",
            (tenant, id),
        )?;
        if over || stopped.is_some() { close(tx, id, stopped.as_deref()) } else { Ok(()) }
    })
}

/// Does row after row until none is left for it.
async fn rows(app: &Shared, actor: &Actor, tenant: &str, id: &str) -> Result<Option<Refusal>> {
    while app.works(tenant) {
        match app.db.write(actor, |tx| run::claim(tx, app.get::<Cases>(), id, None))? {
            Claim::Run(claimed) => run::carry(app, actor, &claimed).await?,
            Claim::Refused(refusal) => return Ok(Some(refusal)),
            Claim::Nothing | Claim::Busy => break,
        }
    }
    Ok(None)
}

/// Whether a batch has rows left and nobody is going on with it.
pub fn idle(app: &App, tx: &Tx, id: &str) -> Result<bool> {
    let going = standing(tx, id)?.is_some_and(|run| run.ended_at.is_none());
    let doing = app.get::<Drivers>().with(|doing| doing.contains(id));
    Ok(!going && !doing && !saved(tx, id)?.state.over())
}
