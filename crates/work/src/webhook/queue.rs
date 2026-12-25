//! Puts messages in the queue, in the transaction of what they are about, and builds them again
//! to check that what is going out is what was queued.

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_cases::work::Revision;
use traza_db::Tx;
use traza_kit::{At, Error, Result, canonical, digest, sha256};

use super::{
    Topic, authorized, rule,
    subscription::{self, Stored},
};
use crate::change::history::{self, Happened, Kept};

/// Messages that one subscription may have waiting.
const WAITING: i64 = 1000;

/// What a message says about a change.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Change {
    pub case_id: String,
    pub watch_id: String,
    pub change_id: String,
    pub version: i64,
    pub change_sha256: String,
    pub history_sha256: String,
    pub reason: Happened,
    pub before_revision: i64,
    pub after_revision: i64,
}

impl From<&Kept> for Change {
    fn from(kept: &Kept) -> Self {
        let Kept { entry, value } = kept;
        Self {
            case_id: value.case_id.clone(),
            watch_id: value.watch_id.clone(),
            change_id: value.change_id.clone(),
            version: value.version,
            change_sha256: entry.change_sha256.clone(),
            history_sha256: entry.sha256.clone(),
            reason: entry.event,
            before_revision: entry.before_revision,
            after_revision: entry.after_revision,
        }
    }
}

/// A message ready to go: its identifier, the version of the case it is about and its text.
pub(super) struct Message {
    pub id: String,
    pub revision: i64,
    pub text: String,
}

fn event_id(of: &Value) -> String {
    format!("evt_{}", &digest(of)[..40])
}

fn about_revision(tenant: &str, work: &Revision) -> Message {
    let data = json!({"case_id": work.case_id, "revision": work.revision, "sha256": work.sha256});
    let text = json!({
        "type": Topic::Revision, "timestamp": work.updated_at.stamp(), "data": data
    });
    Message {
        id: event_id(&json!([tenant, work.case_id, work.revision])),
        revision: work.revision,
        text: canonical(&text),
    }
}

fn about_change(tenant: &str, kept: &Kept) -> Result<Message> {
    let when = kept.entry.recorded_at.ok_or_else(invalid)?;
    let text = json!({
        "type": Topic::Change, "timestamp": when.stamp(), "data": Change::from(kept)
    });
    let of = (&kept.value.change_id, kept.value.version, &kept.entry.sha256);
    Ok(Message {
        id: event_id(&json!([Topic::Change, tenant, of.0, of.1, of.2])),
        revision: kept.entry.after_revision,
        text: canonical(&text),
    })
}

/// Queues the message about a new version of a case for every system that wants it.
pub fn revision(tx: &Tx, work: &Revision) -> Result<()> {
    let message = about_revision(tx.tenant()?, work);
    for subscription in receivers(tx, &work.case_id, Topic::Revision)? {
        insert(tx, &subscription, &message)?;
    }
    Ok(())
}

/// The same for a change that a watch found.
pub fn change(tx: &Tx, kept: &Kept) -> Result<()> {
    let tenant = tx.tenant()?;
    let message = about_change(tenant, kept)?;
    for subscription in receivers(tx, &kept.value.case_id, Topic::Change)? {
        if let Some(delivery) = insert(tx, &subscription, &message)? {
            tx.run(
                "INSERT INTO webhook_change_binding VALUES (?, ?, ?, ?)",
                (delivery, tenant, &kept.value.change_id, kept.value.version),
            )?;
        }
    }
    Ok(())
}

/// Live subscriptions of a case whose creator may still read it.
fn receivers(tx: &Tx, case: &str, topic: Topic) -> Result<Vec<Stored>> {
    rule::follow(tx, case, topic)?;
    let mut live = subscription::live(tx, case, topic)?;
    live.retain(|item| {
        authorized(tx, &item.subscription.created_by, &item.subscription.case_id).is_ok()
    });
    Ok(live)
}

/// Queues a message and answers its delivery, or nothing when it was already there.
fn insert(tx: &Tx, item: &Stored, message: &Message) -> Result<Option<String>> {
    let subscription = &item.subscription;
    let known = tx.exists(
        "SELECT 1 FROM webhook_delivery WHERE subscription_id = ? AND event_id = ?",
        (&subscription.subscription_id, &message.id),
    )?;
    if known {
        return Ok(None);
    }
    let waiting = tx.count(
        "SELECT COUNT(*) FROM webhook_delivery
         WHERE subscription_id = ? AND state IN ('pending', 'sending')",
        [&subscription.subscription_id],
    )?;
    if waiting >= WAITING {
        return Err(Error::invalid(
            "WEBHOOK_BACKPRESSURE",
            "Un aviso automático de este caso tiene demasiados mensajes sin entregar. Retíralo antes de seguir.",
        ));
    }
    let id = tx.id("delivery");
    tx.run(
        "INSERT INTO webhook_delivery
            (delivery_id, subscription_id, tenant_id, case_id, event_id, revision, payload,
             payload_sha256, state, next_attempt_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
        (
            &id,
            &subscription.subscription_id,
            &subscription.tenant_id,
            &subscription.case_id,
            &message.id,
            message.revision,
            &message.text,
            sha256(&message.text),
            tx.now(),
        ),
    )?;
    Ok(Some(id))
}

pub(super) fn invalid() -> Error {
    Error::integrity(
        "WEBHOOK_PAYLOAD_INVALID",
        "El mensaje guardado no coincide con el registro del que habla.",
    )
}

/// What a queued message has to match.
pub(super) struct Queued<'a> {
    pub delivery: &'a str,
    pub case: &'a str,
    pub event: &'a str,
    pub revision: i64,
    pub text: &'a str,
    pub sha256: &'a str,
}

/// Builds a message again from the records and checks that it is the one in the queue. Answers
/// what it is about.
pub(super) fn check(tx: &Tx, queued: &Queued) -> Result<(Topic, Option<Change>)> {
    let tenant = tx.tenant()?;
    let bound = tx.one(
        "SELECT change_id, version FROM webhook_change_binding
         WHERE delivery_id = ? AND tenant_id = ?",
        (queued.delivery, tenant),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, i64>(1)?)),
    )?;
    let same = |message: &Message| {
        message.id == queued.event
            && message.revision == queued.revision
            && message.text == queued.text
            && sha256(&message.text) == queued.sha256
    };
    if let Some((change, version)) = bound {
        let kept = history::sealed(tx, &change, version)?.ok_or_else(invalid)?;
        let sound = kept.value.case_id == queued.case && same(&about_change(tenant, &kept)?);
        return if sound { Ok((Topic::Change, Some((&kept).into()))) } else { Err(invalid()) };
    }
    let (updated, sha256) = tx
        .one(
            "SELECT updated_at, sha256 FROM work_revision
             WHERE tenant_id = ? AND case_id = ? AND revision = ?",
            (tenant, queued.case, queued.revision),
            |row| Ok((row.get::<_, At>(0)?, row.get::<_, String>(1)?)),
        )?
        .ok_or_else(invalid)?;
    let text = json!({
        "type": Topic::Revision,
        "timestamp": updated.stamp(),
        "data": {"case_id": queued.case, "revision": queued.revision, "sha256": sha256},
    });
    let message = Message {
        id: event_id(&json!([tenant, queued.case, queued.revision])),
        revision: queued.revision,
        text: canonical(&text),
    };
    if same(&message) { Ok((Topic::Revision, None)) } else { Err(invalid()) }
}
