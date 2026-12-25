//! The rows of a batch: each one is claimed, its lists are asked outside any transaction, and
//! what they said is saved together with the end of the row.

use std::collections::HashSet;

use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_cases::{Cases, work::Revision};
use traza_db::{Actor, Key, Lease, Tx};
use traza_kit::{Check, Error, Limit, Result, Rule, rule};
use traza_market::lists::compared;
use traza_source::usage::{self, Ending, Outcome, Refusal, Unit, Workflow};
use traza_web::{Caller, Shared};

use super::{Batch, Item, ItemState, get, saved, unit_key};
use crate::{
    lease,
    refresh::{self, Asked, Found, Save, policy_of},
    store::{self, Receipt, WRITE},
    watch,
};

/// Rows of one batch that ask the sources at the same time.
pub(super) const TOGETHER: usize = 2;
/// Attempts at one row before it counts as failed.
const ATTEMPTS: i64 = 3;

/// A row that began.
pub struct Claimed {
    batch: String,
    row: String,
    generation: i64,
    work: Revision,
    lease: Lease,
}

impl Claimed {
    fn key(&self) -> String {
        unit_key(&self.batch, &self.row)
    }
}

pub enum Claim {
    Run(Box<Claimed>),
    /// There is nothing left for this run.
    Nothing,
    /// The other rows that began have to end first.
    Busy,
    Refused(Refusal),
}

fn live(tx: &Tx, item: &Item) -> bool {
    item.state == ItemState::Running && item.lease_until.is_some_and(|until| until > tx.now())
}

/// Leases that a program that stopped left behind end at once.
fn revive(tx: &Tx, batch: &mut Batch) -> Result<()> {
    let leases = tx.all(
        "SELECT row_id, lease_token, lease_until FROM repeat_item_lease
         WHERE tenant_id = ? AND batch_id = ?",
        (&batch.tenant_id, &batch.batch_id),
        |row| Ok((row.get::<_, String>(0)?, Lease { token: row.get(1)?, until: row.get(2)? })),
    )?;
    for item in batch.items.iter_mut().filter(|item| item.state == ItemState::Running) {
        let held = leases.iter().find(|(row, _)| *row == item.row.row_id);
        if held.is_none_or(|(_, lease)| !lease.live(tx.now())) {
            item.lease_until = Some(tx.now());
        }
    }
    Ok(())
}

/// Why a row cannot run now, or its case and what it asks.
fn ready(
    tx: &Tx,
    cases: &Cases,
    policy: &str,
    item: &Item,
) -> Result<Result<Revision, &'static str>> {
    if item.attempts >= ATTEMPTS {
        return Ok(Err("ATTEMPT_LIMIT"));
    }
    let work = match cases.get(tx, &item.row.case_id, None) {
        Ok(work) => work,
        Err(error) if store::unavailable(&error) => return Ok(Err("CASE_UNAVAILABLE")),
        Err(error) => return Err(error),
    };
    if policy_of(&work) != policy {
        return Ok(Err("POLICY_VERSION_CHANGED"));
    }
    if store::answers(tx, &work.content.owner).is_err() {
        return Ok(Err("REPEAT_OWNER_INVALID"));
    }
    // What somebody confirmed was the case as it was then.
    if !item.ever_started && Some(work.revision) != item.row.case_revision {
        return Ok(Err("CASE_REVISION_CHANGED"));
    }
    let Ok(asked) = Asked::of(&work) else { return Ok(Err("REPEAT_REFRESH_SCOPE")) };
    asked.allowed(tx)?;
    Ok(Ok(work))
}

/// Takes the next row, only among `rows` when a command chose them.
pub fn claim(tx: &Tx, cases: &Cases, id: &str, rows: Option<&HashSet<String>>) -> Result<Claim> {
    store::scope(tx, WRITE)?;
    let mut batch = saved(tx, id)?;
    if batch.state.over() {
        return Ok(Claim::Nothing);
    }
    revive(tx, &mut batch)?;
    if batch.items.iter().filter(|item| live(tx, item)).count() >= TOGETHER {
        return Ok(Claim::Busy);
    }
    let policy = batch.policy_version.clone();
    let mut changed = false;
    for at in 0..batch.items.len() {
        let item = &mut batch.items[at];
        let chosen = rows.is_none_or(|rows| rows.contains(&item.row.row_id));
        let free = item.state == ItemState::Pending
            || (item.state == ItemState::Running && !live(tx, item));
        if !chosen || !free {
            continue;
        }
        changed = true;
        let work = match ready(tx, cases, &policy, item)? {
            Ok(work) => work,
            Err(code) => {
                usage::release(tx, &unit_key(id, &item.row.row_id), Outcome::Interrupted)?;
                item.state = ItemState::Failed;
                item.error_code = Some(code.into());
                item.lease_until = None;
                continue;
            }
        };
        let claimed = Claimed {
            batch: id.to_owned(),
            row: item.row.row_id.clone(),
            generation: item.refresh_generation,
            lease: lease::new(tx),
            work,
        };
        let unit = Unit {
            workflow: Workflow::Batch,
            logical_key: &claimed.key(),
            resource_id: id,
            case_id: &claimed.work.case_id,
            case_revision: Some(claimed.work.revision),
        };
        let who = compared(&claimed.work)?;
        if let Some(refusal) = lease::admit(tx, &unit, &who, &claimed.lease)? {
            item.state = ItemState::Pending;
            item.lease_until = None;
            batch.save(tx)?;
            return Ok(Claim::Refused(refusal));
        }
        item.state = ItemState::Running;
        item.lease_until = Some(claimed.lease.until);
        item.attempts += 1;
        item.ever_started = true;
        tx.run(
            "INSERT OR REPLACE INTO repeat_item_lease VALUES (?, ?, ?, ?, ?)",
            (&batch.tenant_id, id, &claimed.row, &claimed.lease.token, claimed.lease.until),
        )?;
        batch.save(tx)?;
        return Ok(Claim::Run(Box::new(claimed)));
    }
    if changed {
        batch.save(tx)?;
    }
    let waiting = batch.items.iter().any(|item| live(tx, item));
    Ok(if waiting { Claim::Busy } else { Claim::Nothing })
}

/// Saves the end of a row: its case, the unit it used and its result, which its repeated rows
/// share.
pub fn finish(tx: &Tx, cases: &Cases, claimed: &Claimed, found: &Result<Found>) -> Result<Batch> {
    store::scope(tx, WRITE)?;
    let mut batch = saved(tx, &claimed.batch)?;
    let held = tx.one(
        "SELECT lease_token, lease_until FROM repeat_item_lease
         WHERE tenant_id = ? AND batch_id = ? AND row_id = ?",
        (&batch.tenant_id, &claimed.batch, &claimed.row),
        |row| Ok(Lease { token: row.get(0)?, until: row.get(1)? }),
    )?;
    lease::holds(&claimed.lease, held.as_ref(), tx.now())?;
    let (state, code, revision) = match found {
        Ok(found) => read(tx, cases, claimed, &batch.policy_version, found)?,
        Err(error) => {
            let code = lease::failure(error);
            let ending = Ending {
                outcome: Outcome::Failed,
                source_calls: None,
                sources: Vec::new(),
                error_code: Some(&code),
            };
            record(tx, claimed, claimed.work.revision, &ending)?;
            (ItemState::Failed, Some(code), None)
        }
    };
    for item in &mut batch.items {
        if item.row.row_id == claimed.row {
            item.state = state;
            item.lease_until = None;
            item.error_code.clone_from(&code);
            item.result_revision = revision.or(item.result_revision);
        } else if item.row.duplicate_of.as_ref() == Some(&claimed.row) {
            item.error_code.clone_from(&code);
            item.result_revision = revision.or(item.result_revision);
        }
    }
    tx.run(
        "DELETE FROM repeat_item_lease WHERE tenant_id = ? AND batch_id = ? AND row_id = ?",
        (&batch.tenant_id, &claimed.batch, &claimed.row),
    )?;
    batch.save(tx)?;
    let event = store::event("batch_item_completed", &claimed.batch)
        .meta("row_id", &claimed.row)
        .meta("state", state)
        .meta("revision", revision);
    tx.audit(event)?;
    Ok(batch)
}

type Ended = (ItemState, Option<String>, Option<i64>);

fn read(tx: &Tx, cases: &Cases, claimed: &Claimed, policy: &str, found: &Found) -> Result<Ended> {
    let work = cases.get(tx, &claimed.work.case_id, None)?;
    if policy_of(&work) != policy {
        return Err(Error::conflict(
            "POLICY_VERSION_CHANGED",
            "La política del caso cambió mientras se revisaba.",
        ));
    }
    refresh::same_question(&claimed.work, &work)?;
    let run = format!("{}:{}", claimed.key(), claimed.generation);
    let seen = refresh::keep(tx, cases, &work, found, &run, Save::Always)?;
    record(tx, claimed, seen.case_revision, &seen.ending())?;
    watch::run::learn(tx, &seen)?;
    let revision = Some(seen.case_revision);
    Ok(if seen.whole() {
        (ItemState::Succeeded, None, revision)
    } else {
        (ItemState::Failed, Some("SOURCE_INCOMPLETE".into()), revision)
    })
}

fn record(tx: &Tx, claimed: &Claimed, revision: i64, ending: &Ending) -> Result<()> {
    let unit = Unit {
        workflow: Workflow::Batch,
        logical_key: &claimed.key(),
        resource_id: &claimed.batch,
        case_id: &claimed.work.case_id,
        case_revision: Some(revision),
    };
    usage::record(tx, &unit, ending).map(|_| ())
}

/// Reads one row that began and saves how it ended. When somebody stopped the batch meanwhile
/// its answer is dropped.
pub async fn carry(app: &Shared, actor: &Actor, claimed: &Claimed) -> Result<()> {
    let cases = app.get::<Cases>();
    let found = refresh::ask(app, &claimed.work).await;
    if let Err(error) = &found {
        tracing::warn!(batch = claimed.batch, code = error.code(), "row not read");
    }
    match app.db.write(actor, |tx| finish(tx, cases, claimed, &found)) {
        Ok(_) => Ok(()),
        Err(error) if lost(&error) => Ok(()),
        Err(error) => {
            tracing::warn!(batch = claimed.batch, code = error.code(), "row not saved");
            app.db.write(actor, |tx| finish(tx, cases, claimed, &Err(error.clone()))).map(|_| ())
        }
    }
}

fn lost(error: &Error) -> bool {
    error.is("REPEAT_LEASE_CONFLICT") || error.is("REPEAT_LEASE_EXPIRED")
}

/// How many rows to do before answering.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Execute {
    #[serde(default)]
    pub expected_version: Option<i64>,
    #[serde(default)]
    pub max_items: Limit<10, 10>,
}

impl Check for Execute {
    fn check(&self) -> Result<(), Rule> {
        rule!(self.expected_version.is_none_or(|version| version > 0), "VERSION_INVALID");
        Ok(())
    }
}

/// What one command runs. Its receipt is kept as it goes on, so sending it again shows how far
/// it got and never starts more rows.
#[derive(Debug, Clone, Serialize, Deserialize)]
struct Execution {
    kind: String,
    batch: Batch,
    row_ids: Vec<String>,
    completed_rows: Vec<String>,
    next_version: i64,
    finished: bool,
}

fn receipt(id: &str, body: &Execute, key: &Key) -> Receipt {
    let asked = json!({
        "id": id, "expected_version": body.expected_version, "max_items": body.max_items
    });
    Receipt::new(key, "batch.execute", &asked)
}

/// Chooses the rows of a command, or answers how the same command stands.
fn admit(tx: &Tx, id: &str, body: &Execute, receipt: &Receipt) -> Result<Execution> {
    store::scope(tx, WRITE)?;
    let mut batch = get(tx, id)?;
    if let Some(done) = receipt.answer::<Execution>(tx)? {
        return Ok(Execution { finished: true, ..done });
    }
    if let Some(expected) = body.expected_version {
        store::same_version(batch.version, expected)?;
    }
    revive(tx, &mut batch)?;
    if batch.items.iter().any(|item| live(tx, item)) {
        return Err(Error::conflict(
            "REPEAT_EXECUTION_ACTIVE",
            "Este lote ya está en marcha. Espera a que terminen las filas que empezaron.",
        ));
    }
    let free = |item: &&Item| matches!(item.state, ItemState::Pending | ItemState::Running);
    let rows: Vec<String> = if batch.state.over() {
        Vec::new()
    } else {
        let free = batch.items.iter().filter(free).take(*body.max_items);
        free.map(|item| item.row.row_id.clone()).collect()
    };
    batch.save(tx)?;
    tx.audit(store::event("batch_execution_admitted", id).meta("rows", &rows))?;
    let execution = Execution {
        kind: "batch.execution/1".into(),
        next_version: batch.version,
        finished: rows.is_empty(),
        row_ids: rows,
        completed_rows: Vec::new(),
        batch,
    };
    receipt.keep(tx, &execution)?;
    Ok(execution)
}

/// Runs some rows of a batch and answers how it stands when they end. Leaving does not stop
/// them.
pub async fn execute(caller: &Caller, id: &str, body: Execute, key: &Key) -> Result<Batch> {
    let receipt = receipt(id, &body, key);
    let execution = caller.write(|tx| admit(tx, id, &body, &receipt))?;
    if execution.finished {
        return Ok(execution.batch);
    }
    let (app, actor) = (caller.app.clone(), caller.actor.clone());
    tokio::spawn(async move { follow(&app, &actor, execution, &receipt).await })
        .await
        .map_err(Error::internal)?
}

async fn follow(
    app: &Shared,
    actor: &Actor,
    mut execution: Execution,
    receipt: &Receipt,
) -> Result<Batch> {
    let cases = app.get::<Cases>();
    let id = execution.batch.batch_id.clone();
    let mut left: HashSet<String> = execution.row_ids.iter().cloned().collect();
    let mut refused = None;
    while !left.is_empty() {
        // Somebody who stops or orders the batch again ends this command.
        let claimed = match app.db.write(actor, |tx| {
            store::same_version(saved(tx, &id)?.version, execution.next_version)?;
            let claim = claim(tx, cases, &id, Some(&left))?;
            Ok((claim, saved(tx, &id)?.version))
        }) {
            Ok((Claim::Run(claimed), version)) => {
                execution.next_version = version;
                claimed
            }
            Ok((Claim::Refused(refusal), _)) => {
                refused = Some(refusal);
                break;
            }
            Ok((Claim::Nothing | Claim::Busy, _)) => break,
            Err(error) if error.is("REPEAT_VERSION_CONFLICT") => break,
            Err(error) => return Err(error),
        };
        carry(app, actor, &claimed).await?;
        left.remove(&claimed.row);
        execution.completed_rows.push(claimed.row.clone());
        app.db.write(actor, |tx| {
            execution.batch = saved(tx, &id)?;
            execution.next_version = execution.batch.version;
            receipt.keep(tx, &execution)
        })?;
    }
    let done = execution.completed_rows.len();
    let batch = app.db.write(actor, |tx| {
        execution.batch = saved(tx, &id)?;
        execution.next_version = execution.batch.version;
        execution.finished = true;
        receipt.keep(tx, &execution)?;
        Ok(execution.batch.clone())
    })?;
    match refused {
        Some(refusal) => Err(lease::refused(&refusal).with("attempts_in_this_run", done)),
        None => Ok(batch),
    }
}
