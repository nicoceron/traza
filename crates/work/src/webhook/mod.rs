//! Signed messages to other systems when a case gets a new version or a watch finds a change.
//!
//! A message is queued in the transaction that causes it and sent later, so nothing goes out
//! about something that was not saved. It names records and their digests, never what they say.

pub mod address;
pub mod delivery;
pub mod queue;
pub mod rule;
pub mod send;
pub mod subscription;

use serde::{Serialize, de::DeserializeOwned};
use serde_json::json;
use traza_db::{Event, Key, Tx};
use traza_kit::{Error, Result, canonical, choice, digest};

use crate::store::READ;

pub const MANAGE: &str = "webhook:manage";

choice! {
    /// What a message is about.
    #[derive(Default)]
    pub enum Topic {
        #[default]
        Revision = "case.revision.changed" => "Hay una versión nueva del caso",
        Change = "watch.change.detected" => "Un seguimiento encontró un cambio",
    }
}

/// The workspace, for someone who may manage its messages.
pub fn scope<'a>(tx: &'a Tx) -> Result<&'a str> {
    tx.require(MANAGE)?;
    tx.tenant()
}

fn missing() -> Error {
    Error::missing("WEBHOOK_NOT_FOUND", "Ese aviso no existe o no tienes acceso.")
}

fn revoked() -> Error {
    Error::forbidden(
        "WEBHOOK_AUTHORITY_REVOKED",
        "Quien creó este aviso ya no tiene acceso, o el aviso se retiró.",
    )
}

fn event(name: &str, id: &str) -> Event {
    Event::new(name, MANAGE, "webhook", id).reason("scoped_webhook")
}

/// A command about messages, as its receipt knows it.
struct Receipt {
    key: String,
    request: String,
}

impl Receipt {
    fn new(key: &Key, action: &str, body: &impl Serialize) -> Self {
        Self { key: digest(&key.as_str()), request: digest(&json!([action, body])) }
    }

    fn answer<T: DeserializeOwned>(&self, tx: &Tx) -> Result<Option<T>> {
        let kept = tx.one(
            "SELECT actor_id, request_hash, payload_json FROM webhook_operation
             WHERE tenant_id = ? AND key_hash = ?",
            (tx.tenant()?, &self.key),
            |row| {
                Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?, row.get::<_, String>(2)?))
            },
        )?;
        let Some((who, request, payload)) = kept else { return Ok(None) };
        if who != tx.principal_id()? || request != self.request {
            return Err(Error::conflict(
                "WEBHOOK_KEY_CONFLICT",
                "Esa clave ya se usó para otra solicitud.",
            ));
        }
        Ok(Some(serde_json::from_str(&payload)?))
    }

    fn keep(&self, tx: &Tx, answer: &impl Serialize) -> Result<()> {
        tx.run(
            "INSERT INTO webhook_operation VALUES (?, ?, ?, ?, ?)",
            (tx.tenant()?, &self.key, tx.principal_id()?, &self.request, canonical(answer)),
        )?;
        Ok(())
    }
}

/// The answer kept for a key. Only whoever sent the command reads it.
pub fn operation(tx: &Tx, key: &str) -> Result<serde_json::Value> {
    let tenant = scope(tx)?;
    let kept: Option<serde_json::Value> = tx.doc(
        "SELECT payload_json FROM webhook_operation
         WHERE tenant_id = ? AND key_hash = ? AND actor_id = ?",
        (tenant, digest(&key), tx.principal_id()?),
    )?;
    let kept = kept.ok_or_else(|| {
        Error::missing(
            "WEBHOOK_OPERATION_NOT_FOUND",
            "Todavía no hay una respuesta guardada para esa solicitud.",
        )
    })?;
    if let Some(id) = kept["delivery_id"].as_str() {
        delivery::get(tx, id)?;
    }
    Ok(kept)
}

/// Fails unless whoever created something may still do it: active, with both permissions, a key
/// that has not expired and a case that can be opened. `tx` acts inside their workspace.
fn authorized(tx: &Tx, creator: &str, case: &str) -> Result<()> {
    let (person, _) = tx.member(creator).map_err(|_| revoked())?;
    if !person.can(MANAGE) || !person.can(READ) {
        return Err(revoked());
    }
    traza_cases::folder::visible(tx, case).map(|_| ()).map_err(|_| revoked())
}
