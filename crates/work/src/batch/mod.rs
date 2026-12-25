//! Batches: the same review for many counterparties at once, with what became of each one.

pub mod export;
pub mod file;
pub mod intake;
pub mod preview;
pub mod results;
pub mod run;
pub mod sheet;
pub mod start;
pub mod unattended;

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_cases::Cases;
use traza_db::{Key, Tx};
use traza_kit::{At, Error, Result, canonical, choice};
use traza_source::usage::{self, Outcome};

use crate::store::{self, READ, Receipt, WRITE};
use preview::{Confirm, PreviewRow};

choice! {
    /// What became of one row.
    pub enum ItemState {
        Pending = "pending" => "Por revisar",
        Running = "running" => "Revisando",
        Succeeded = "succeeded" => "Revisada",
        Failed = "failed" => "No se pudo",
        Cancelled = "cancelled" => "Detenida",
        Duplicate = "duplicate" => "Repetida",
    }
}

choice! {
    /// Where a batch is.
    pub enum BatchState {
        Queued = "queued" => "Por empezar",
        Running = "running" => "En curso",
        Completed = "completed" => "Terminado",
        Partial = "partial" => "Terminado con fallas",
        Cancelled = "cancelled" => "Detenido",
    }
}

impl BatchState {
    /// Nothing is left to do unless somebody orders it.
    pub fn over(self) -> bool {
        matches!(self, Self::Completed | Self::Partial | Self::Cancelled)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Item {
    #[serde(flatten)]
    pub row: PreviewRow,
    pub state: ItemState,
    #[serde(default)]
    pub attempts: i64,
    #[serde(default)]
    pub ever_started: bool,
    /// Goes up each time that a row with a result is ordered again.
    #[serde(default = "first")]
    pub refresh_generation: i64,
    #[serde(default)]
    pub result_revision: Option<i64>,
    #[serde(default)]
    pub error_code: Option<String>,
    #[serde(default)]
    pub lease_until: Option<At>,
}

fn first() -> i64 {
    1
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Batch {
    pub batch_id: String,
    pub tenant_id: String,
    pub title: String,
    pub policy_version: String,
    pub version: i64,
    pub state: BatchState,
    pub items: Vec<Item>,
    pub created_at: At,
    pub updated_at: At,
}

/// The unit of the quota that a row of a batch uses.
fn unit_key(batch: &str, row: &str) -> String {
    format!("repeat:{batch}:{row}")
}

impl Batch {
    pub fn cases(&self) -> Vec<&str> {
        self.items.iter().map(|item| item.row.case_id.as_str()).collect()
    }

    /// Rows in each state, with a zero for the ones that have none.
    pub fn counts(&self) -> BTreeMap<&'static str, usize> {
        let mut counts: BTreeMap<_, _> =
            ItemState::ALL.iter().map(|state| (state.as_str(), 0)).collect();
        for item in &self.items {
            *counts.entry(item.state.as_str()).or_default() += 1;
        }
        counts
    }

    /// Its state follows from the state of its rows, except when somebody stopped it.
    fn settle(&mut self) {
        let has = |state| self.items.iter().any(|item| item.state == state);
        if self.state != BatchState::Cancelled {
            self.state = if has(ItemState::Running) {
                BatchState::Running
            } else if has(ItemState::Pending) {
                BatchState::Queued
            } else if has(ItemState::Failed) {
                BatchState::Partial
            } else {
                BatchState::Completed
            };
        }
    }

    /// Saves the next version.
    fn save(&mut self, tx: &Tx) -> Result<()> {
        self.version += 1;
        self.updated_at = tx.now();
        self.settle();
        tx.run_one(
            "UPDATE repeat_batch SET version = ?, payload_json = ?
             WHERE tenant_id = ? AND batch_id = ?",
            (self.version, canonical(self), &self.tenant_id, &self.batch_id),
            store::missing,
        )
    }
}

/// A batch as it is saved, also when some of its cases cannot be opened now.
pub fn saved(tx: &Tx, id: &str) -> Result<Batch> {
    let tenant = store::scope(tx, READ)?;
    tx.doc(
        "SELECT payload_json FROM repeat_batch WHERE tenant_id = ? AND batch_id = ?",
        (tenant, id),
    )?
    .ok_or_else(store::missing)
}

/// A batch whose cases the person may all open.
pub fn get(tx: &Tx, id: &str) -> Result<Batch> {
    let batch = saved(tx, id)?;
    store::open(tx, &batch.cases())?;
    Ok(batch)
}

pub fn list(tx: &Tx, after: &str, limit: usize) -> Result<(Vec<Batch>, Option<String>)> {
    let tenant = store::scope(tx, READ)?;
    let rows = tx.docs(
        &format!(
            "SELECT b.payload_json FROM repeat_batch b
             WHERE b.tenant_id = ? AND b.batch_id > ? AND {} ORDER BY b.batch_id LIMIT ?",
            store::whole("b", "items")
        ),
        (tenant, after, limit as i64 + 1),
    )?;
    Ok(store::page(rows, limit, |batch: &Batch| &batch.batch_id))
}

/// A batch in the list of the last ones.
#[derive(Debug, Clone)]
pub struct Recent {
    pub batch_id: String,
    pub title: String,
    pub state: BatchState,
    pub created_at: At,
    pub companies: i64,
    pub done: i64,
    pub failed: i64,
}

/// The last batches, also the ones with a case that the person cannot open. The cursor is the
/// place of the last one that was seen.
pub fn recent(tx: &Tx, before: Option<i64>, limit: usize) -> Result<(Vec<Recent>, Option<i64>)> {
    let tenant = store::scope(tx, READ)?;
    let mut rows = tx.all(
        "SELECT b.rowid, b.batch_id, b.payload_json ->> '$.title', b.payload_json ->> '$.state',
            b.payload_json ->> '$.created_at',
            SUM(i.value ->> '$.state' <> 'duplicate'), SUM(i.value ->> '$.state' = 'succeeded'),
            SUM(i.value ->> '$.state' = 'failed')
         FROM repeat_batch b, json_each(b.payload_json, '$.items') i
         WHERE b.tenant_id = ? AND b.rowid < ?
         GROUP BY b.rowid ORDER BY b.rowid DESC LIMIT ?",
        (tenant, before.unwrap_or(i64::MAX), limit as i64 + 1),
        |row| {
            let batch = Recent {
                batch_id: row.get(1)?,
                title: row.get(2)?,
                state: row.get(3)?,
                created_at: row.get(4)?,
                companies: row.get(5)?,
                done: row.get(6)?,
                failed: row.get(7)?,
            };
            Ok((row.get::<_, i64>(0)?, batch))
        },
    )?;
    let more = rows.len() > limit;
    rows.truncate(limit);
    let next = rows.last().filter(|_| more).map(|(place, _)| *place);
    Ok((rows.into_iter().map(|(_, batch)| batch).collect(), next))
}

/// Saves a batch whose rows are still as somebody saw them.
pub fn create(tx: &Tx, cases: &Cases, body: &Confirm, key: &Key) -> Result<Batch> {
    let tenant = store::scope(tx, WRITE)?;
    let receipt = Receipt::new(key, "batch.create", body);
    if let Some(done) = receipt.answer::<Batch>(tx)? {
        get(tx, &done.batch_id)?;
        return Ok(done);
    }
    let seen = preview::preview(tx, cases, &body.input)?;
    if seen.preview_sha256 != body.preview_sha256.as_str() {
        return Err(Error::conflict(
            "BATCH_PREVIEW_CHANGED",
            "Algún caso cambió después de que revisaste el lote. Revísalo otra vez antes de empezar.",
        ));
    }
    if seen.rows.iter().any(|row| row.error.is_some()) {
        return Err(Error::invalid(
            "BATCH_INVALID_ROWS",
            "Hay filas que no se pueden revisar. Corrígelas o quítalas antes de empezar.",
        ));
    }
    let items = seen.rows.into_iter().map(|row| Item {
        state: if row.duplicate_of.is_some() { ItemState::Duplicate } else { ItemState::Pending },
        row,
        attempts: 0,
        ever_started: false,
        refresh_generation: 1,
        result_revision: None,
        error_code: None,
        lease_until: None,
    });
    let batch = Batch {
        batch_id: tx.id("batch"),
        tenant_id: tenant.into(),
        title: body.input.title.to_string(),
        policy_version: body.input.policy_version.to_string(),
        version: 1,
        state: BatchState::Queued,
        items: items.collect(),
        created_at: tx.now(),
        updated_at: tx.now(),
    };
    tx.run(
        "INSERT INTO repeat_batch VALUES (?, ?, ?, ?)",
        (tenant, &batch.batch_id, batch.version, canonical(&batch)),
    )?;
    let event = store::event("batch_created", &batch.batch_id)
        .meta("items", batch.items.len())
        .meta("maximum_source_calls", seen.maximum_source_calls);
    tx.audit(event)?;
    receipt.keep(tx, &batch)?;
    Ok(batch)
}

choice! {
    /// What somebody orders about a whole batch.
    pub enum Order {
        Cancel = "cancel" => "Detener",
        Resume = "resume" => "Reintentar",
    }
}

/// Stops a batch, or puts back in the queue the rows that failed or were stopped. A case that
/// can no longer be opened does not keep anybody from stopping the rest.
pub fn command(
    tx: &Tx,
    cases: &Cases,
    id: &str,
    order: Order,
    expected: i64,
    key: &Key,
) -> Result<Batch> {
    store::scope(tx, WRITE)?;
    let mut batch = saved(tx, id)?;
    let asked = json!({"id": id, "action": order, "expected_version": expected});
    let receipt = Receipt::new(key, "batch.command", &asked);
    if let Some(done) = receipt.answer(tx)? {
        return Ok(done);
    }
    store::same_version(batch.version, expected)?;
    match order {
        Order::Cancel => stop(tx, &mut batch)?,
        Order::Resume => again(tx, cases, &mut batch)?,
    }
    batch.save(tx)?;
    tx.audit(store::event(&format!("batch_{order}"), id))?;
    receipt.keep(tx, &batch)?;
    Ok(batch)
}

fn stop(tx: &Tx, batch: &mut Batch) -> Result<()> {
    for item in &mut batch.items {
        if item.state == ItemState::Running {
            // The sources may already have answered, so nobody says that they were not asked.
            usage::release(tx, &unit_key(&batch.batch_id, &item.row.row_id), Outcome::Cancelled)?;
        }
        if matches!(item.state, ItemState::Pending | ItemState::Running) {
            item.state = ItemState::Cancelled;
            item.lease_until = None;
        }
    }
    tx.run(
        "DELETE FROM repeat_item_lease WHERE tenant_id = ? AND batch_id = ?",
        (&batch.tenant_id, &batch.batch_id),
    )?;
    batch.state = BatchState::Cancelled;
    unattended::close(tx, &batch.batch_id, None)
}

fn again(tx: &Tx, cases: &Cases, batch: &mut Batch) -> Result<()> {
    for item in &mut batch.items {
        if !matches!(item.state, ItemState::Failed | ItemState::Cancelled) {
            continue;
        }
        // Whoever orders it again knows that the case may have changed since they saw it.
        let current = match cases.get(tx, &item.row.case_id, None) {
            Ok(work) => work.revision,
            Err(error) if store::unavailable(&error) => {
                item.state = ItemState::Failed;
                item.error_code = Some("CASE_UNAVAILABLE".into());
                continue;
            }
            Err(error) => return Err(error),
        };
        if item.result_revision.is_some() {
            item.refresh_generation += 1;
        }
        item.row.case_revision = Some(current);
        item.ever_started = false;
        item.state = ItemState::Pending;
        item.error_code = None;
        item.attempts = 0;
    }
    batch.state = BatchState::Queued;
    Ok(())
}
