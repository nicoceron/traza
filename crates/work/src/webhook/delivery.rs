//! Messages that were queued, how far each one got and every attempt to send it.

use serde::{Deserialize, Serialize};
use traza_cases::folder::VISIBLE;
use traza_db::{Key, Tx};
use traza_kit::{At, Error, Result, choice, rusqlite::Row};

use super::{
    Receipt, Topic, authorized, event, missing,
    queue::{self, Change, Queued},
    scope, subscription,
};
use crate::store::READ;

/// Times that somebody can order a message again.
pub const REDRIVES: i64 = 2;

choice! {
    /// How far a message got.
    pub enum State {
        Pending = "pending" => "Por enviar",
        Sending = "sending" => "Enviando",
        Delivered = "delivered" => "Entregado",
        Dead = "dead" => "Sin entregar",
        Cancelled = "cancelled" => "Cancelado",
    }
}

choice! {
    /// What one attempt achieved.
    pub enum Outcome {
        Sending = "sending" => "En curso",
        Accepted = "accepted" => "Lo recibió",
        Rejected = "rejected" => "Lo rechazó",
        Unknown = "unknown" => "No sabemos si llegó",
        Cancelled = "cancelled" => "Cancelado",
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Delivery {
    pub delivery_id: String,
    pub subscription_id: String,
    pub tenant_id: String,
    pub case_id: String,
    pub event_id: String,
    pub revision: i64,
    pub payload_sha256: String,
    pub event_type: Topic,
    pub change: Option<Change>,
    pub state: State,
    pub attempts: i64,
    pub redrives: i64,
    pub next_attempt_at: At,
    pub last_error: Option<String>,
    pub last_http_status: Option<i64>,
    pub delivered_at: Option<At>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Attempt {
    pub attempt: i64,
    pub started_at: At,
    pub completed_at: Option<At>,
    pub outcome: Outcome,
    pub http_status: Option<i64>,
    pub error_code: Option<String>,
    pub response_sha256: Option<String>,
}

const COLUMNS: &str = "d.delivery_id, d.subscription_id, d.tenant_id, d.case_id, d.event_id,
    d.revision, d.payload_sha256, d.state, d.attempts, d.redrives, d.next_attempt_at,
    d.last_error, d.last_http_status, d.delivered_at, d.payload";

fn stored(row: &Row) -> traza_kit::rusqlite::Result<(Delivery, String)> {
    let delivery = Delivery {
        delivery_id: row.get(0)?,
        subscription_id: row.get(1)?,
        tenant_id: row.get(2)?,
        case_id: row.get(3)?,
        event_id: row.get(4)?,
        revision: row.get(5)?,
        payload_sha256: row.get(6)?,
        event_type: Topic::Revision,
        change: None,
        state: row.get(7)?,
        attempts: row.get(8)?,
        redrives: row.get(9)?,
        next_attempt_at: row.get(10)?,
        last_error: row.get(11)?,
        last_http_status: row.get(12)?,
        delivered_at: row.get(13)?,
    };
    Ok((delivery, row.get(14)?))
}

/// Checks a queued message against its records and says what it is about.
fn checked(tx: &Tx, (delivery, text): (Delivery, String)) -> Result<(Delivery, String)> {
    let queued = Queued {
        delivery: &delivery.delivery_id,
        case: &delivery.case_id,
        event: &delivery.event_id,
        revision: delivery.revision,
        text: &text,
        sha256: &delivery.payload_sha256,
    };
    let (event_type, change) = queue::check(tx, &queued)?;
    Ok((Delivery { event_type, change, ..delivery }, text))
}

/// A message for the program itself, whoever it belongs to inside the workspace.
pub(super) fn find(tx: &Tx, id: &str) -> Result<(Delivery, String)> {
    let row = tx.one(
        &format!(
            "SELECT {COLUMNS} FROM webhook_delivery d WHERE d.tenant_id = ? AND d.delivery_id = ?"
        ),
        (tx.tenant()?, id),
        stored,
    )?;
    checked(tx, row.ok_or_else(missing)?)
}

/// A message with its exact text, for someone who may read its case.
pub fn message(tx: &Tx, id: &str) -> Result<(Delivery, String)> {
    scope(tx)?;
    tx.require(READ)?;
    let found = find(tx, id)?;
    traza_cases::folder::visible(tx, &found.0.case_id)?;
    Ok(found)
}

pub fn get(tx: &Tx, id: &str) -> Result<Delivery> {
    message(tx, id).map(|(delivery, _)| delivery)
}

fn listed(
    tx: &Tx,
    condition: &str,
    params: impl traza_kit::rusqlite::Params,
) -> Result<Vec<Delivery>> {
    let rows = tx.all(
        &format!(
            "SELECT {COLUMNS} FROM webhook_delivery d
             JOIN cases_case c ON c.tenant_id = d.tenant_id AND c.case_id = d.case_id
             WHERE {VISIBLE} AND {condition}"
        ),
        params,
        stored,
    )?;
    rows.into_iter().map(|row| checked(tx, row).map(|(delivery, _)| delivery)).collect()
}

pub fn list(tx: &Tx, after: &str, limit: usize) -> Result<Vec<Delivery>> {
    let tenant = scope(tx)?;
    tx.require(READ)?;
    listed(
        tx,
        "d.tenant_id = ? AND d.delivery_id > ? ORDER BY d.delivery_id LIMIT ?",
        (tenant, after, limit as i64),
    )
}

/// The last messages of a subscription, of a rule or of the whole workspace.
pub fn recent(tx: &Tx, notice: Option<&str>, limit: usize) -> Result<Vec<Delivery>> {
    let tenant = scope(tx)?;
    tx.require(READ)?;
    listed(
        tx,
        "d.tenant_id = ?1 AND (?2 IS NULL OR d.subscription_id = ?2 OR d.subscription_id IN (
             SELECT s.subscription_id FROM webhook_rule_subscription s WHERE s.rule_id = ?2))
         ORDER BY d.rowid DESC LIMIT ?3",
        (tenant, notice, limit as i64),
    )
}

/// Messages about one change.
pub fn of_change(tx: &Tx, change: &str, after: &str, limit: usize) -> Result<Vec<Delivery>> {
    let tenant = scope(tx)?;
    crate::change::get(tx, change)?;
    listed(
        tx,
        "d.tenant_id = ?1 AND d.delivery_id > ?3 AND d.delivery_id IN (
             SELECT b.delivery_id FROM webhook_change_binding b
             WHERE b.tenant_id = ?1 AND b.change_id = ?2)
         ORDER BY d.delivery_id LIMIT ?4",
        (tenant, change, after, limit as i64),
    )
}

pub fn attempts(tx: &Tx, id: &str) -> Result<Vec<Attempt>> {
    get(tx, id)?;
    tx.all(
        "SELECT attempt, started_at, completed_at, outcome, http_status, error_code,
            response_sha256
         FROM webhook_attempt WHERE delivery_id = ? ORDER BY attempt",
        [id],
        |row| {
            Ok(Attempt {
                attempt: row.get(0)?,
                started_at: row.get(1)?,
                completed_at: row.get(2)?,
                outcome: row.get(3)?,
                http_status: row.get(4)?,
                error_code: row.get(5)?,
                response_sha256: row.get(6)?,
            })
        },
    )
}

/// Puts a message that nobody accepted in the queue again.
pub fn redrive(tx: &Tx, id: &str, reason: &str, key: &Key) -> Result<Delivery> {
    let delivery = get(tx, id)?;
    let receipt = Receipt::new(key, "redrive", &[id, reason]);
    if let Some(done) = receipt.answer(tx)? {
        return Ok(done);
    }
    let subscription = subscription::find(tx, &delivery.subscription_id)?.subscription;
    if subscription.revoked_at.is_some() {
        return Err(super::revoked());
    }
    authorized(tx, &subscription.created_by, &subscription.case_id)?;
    if delivery.state != State::Dead || delivery.redrives >= REDRIVES {
        return Err(Error::conflict(
            "WEBHOOK_REDRIVE_UNAVAILABLE",
            "Solo se puede volver a enviar un mensaje sin entregar, y hasta dos veces.",
        ));
    }
    tx.run(
        "UPDATE webhook_delivery SET state = 'pending', redrives = redrives + 1,
            next_attempt_at = ?, last_error = NULL WHERE tenant_id = ? AND delivery_id = ?",
        (tx.now(), tx.tenant()?, id),
    )?;
    tx.audit(event("webhook_redriven", id).meta("reason", reason))?;
    let delivery = get(tx, id)?;
    receipt.keep(tx, &delivery)?;
    Ok(delivery)
}
