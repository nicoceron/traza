//! Sends what is in the queue. Each message goes signed as the Standard Webhooks specification
//! says, has one minute to be accepted and is tried again later when nobody answered.

use base64::{Engine, engine::general_purpose::STANDARD};
use chrono::TimeDelta;
use futures::{StreamExt, stream};
use hmac::{Hmac, KeyInit, Mac};
use serde_json::json;
use sha2::Sha256;
use traza_access::plan;
use traza_db::{Actor, Tx};
use traza_kit::{At, Error, Result, canonical, sha256};
use traza_net::{Delivery as Answer, Failure};
use traza_web::{App, Shared};
use url::Url;

use super::{
    address::Courier,
    authorized,
    delivery::{self, Outcome, State},
    event, rule, scope,
    subscription::{self, SECRET},
};

/// Attempts before a message counts as not delivered, each time that it is ordered.
const ATTEMPTS: i64 = 5;
/// Seconds before trying again after each attempt.
const WAITS: [i64; 4] = [60, 300, 1800, 7200];
/// Seconds that one attempt may take before another one takes its place.
const PATIENCE: i64 = 60;
/// Messages sent at the same time, and those of one workspace in each round.
const TOGETHER: usize = 8;
const ROUND: i64 = 50;
const LONGEST: usize = 16_384;

/// One attempt that began.
struct Turn {
    delivery: String,
    tenant: String,
    attempt: i64,
    /// Attempts that this message still has, counting this one.
    left: i64,
    lease: String,
    event: String,
    url: String,
    sealed: String,
    text: String,
}

/// How an attempt ended.
struct Ending {
    accepted: bool,
    retry: bool,
    status: Option<u16>,
    error: Option<&'static str>,
    answer: Option<String>,
}

impl Ending {
    fn failed(error: &'static str) -> Self {
        Self { accepted: false, retry: false, status: None, error: Some(error), answer: None }
    }
}

impl From<Answer> for Ending {
    fn from(answer: Answer) -> Self {
        let status = answer.status.unwrap_or_default();
        let busy = matches!(status, 408 | 425 | 429) || status >= 500;
        let (accepted, retry, error) = match answer.failure {
            None => (true, false, None),
            Some(Failure::TooLong) => (true, false, Some("WEBHOOK_RESPONSE_BOUND")),
            Some(Failure::Refused) => (false, busy, Some("WEBHOOK_HTTP_REJECTED")),
            Some(Failure::Unknown) => (false, true, Some("WEBHOOK_TRANSPORT_UNKNOWN")),
        };
        Self { accepted, retry, status: answer.status, error, answer: answer.answer_sha256 }
    }
}

/// Sends everything that is due, one workspace beside another.
pub async fn run(app: Shared) -> Result<()> {
    let system = Actor::system("webhooks");
    let waiting = "FROM webhook_delivery WHERE state IN ('pending', 'sending')
        AND next_attempt_at <= ?1 AND (lease_until IS NULL OR lease_until <= ?1)";
    let tenants: Vec<String> = app.db.read(&system, |tx| {
        tx.values(&format!("SELECT DISTINCT tenant_id {waiting} ORDER BY tenant_id"), [tx.now()])
    })?;
    let mut due = Vec::new();
    for tenant in tenants.into_iter().filter(|tenant| app.works(tenant)) {
        let ids: Vec<String> = app.db.read(&system, |tx| {
            tx.values(
                &format!(
                    "SELECT delivery_id {waiting} AND tenant_id = ?2
                     ORDER BY next_attempt_at, delivery_id LIMIT ?3"
                ),
                (tx.now(), &tenant, ROUND),
            )
        })?;
        due.extend(ids.into_iter().map(|id| (tenant.clone(), id)));
    }
    let app = &app;
    stream::iter(due)
        .for_each_concurrent(TOGETHER, |(tenant, id)| async move {
            if let Err(error) = one(app, &tenant, &id).await {
                tracing::warn!(delivery = id, code = error.code(), "message not sent");
            }
        })
        .await;
    Ok(())
}

async fn one(app: &App, tenant: &str, id: &str) -> Result<()> {
    let actor = Actor::system("webhooks").within(tenant);
    let Some(turn) = app.db.write(&actor, |tx| claim(tx, id))? else { return Ok(()) };
    let courier = app.get::<Courier>();
    let ready = app.db.read(&actor, |tx| {
        let address = courier.addresses(tx)?.into_iter().any(|address| address.url == turn.url);
        let secret = courier.unseal(&turn.tenant, &turn.url, &turn.sealed)?;
        Ok(address.then_some(secret))
    });
    let ending = match ready {
        Ok(Some(secret)) => post(courier, &secret, &turn.event, &turn.url, &turn.text).await,
        Ok(None) | Err(_) => Ending::failed("WEBHOOK_CONFIGURATION_UNAVAILABLE"),
    };
    app.db.write(&actor, |tx| complete(tx, &turn, &ending))
}

async fn post(courier: &Courier, secret: &str, event: &str, url: &str, text: &str) -> Ending {
    if text.len() > LONGEST {
        return Ending::failed("WEBHOOK_PAYLOAD_BOUND");
    }
    let Ok(headers) = signed(secret, event, At::now(), text) else {
        return Ending::failed("WEBHOOK_CONFIGURATION_UNAVAILABLE");
    };
    match Url::parse(url) {
        // The inbox of Traza accepts everything, and its owner reads it in the same page.
        Ok(url) if url.scheme() == super::address::INBOX => Ending {
            accepted: true,
            retry: false,
            status: Some(200),
            error: None,
            answer: Some(sha256(r#"{"received":true}"#)),
        },
        Ok(url) if courier.out.check(url.as_str()).is_ok() => {
            courier.out.post(url, &headers, text.to_owned()).await.into()
        }
        _ => Ending::failed("WEBHOOK_ENDPOINT_REJECTED"),
    }
}

/// The three headers with which a receiver checks that a message comes from here, that nobody
/// changed it and that it is not an old one sent again.
fn signed(secret: &str, event: &str, now: At, text: &str) -> Result<[(&'static str, String); 3]> {
    let key = secret.strip_prefix(SECRET).and_then(|key| STANDARD.decode(key).ok());
    let key = key.filter(|key| key.len() == 32).ok_or_else(|| {
        Error::integrity("WEBHOOK_SIGNING_KEY_INVALID", "El secreto guardado está dañado.")
    })?;
    let seconds = now.timestamp().to_string();
    let mut proof = Hmac::<Sha256>::new_from_slice(&key).map_err(Error::internal)?;
    proof.update(format!("{event}.{seconds}.{text}").as_bytes());
    let proof = STANDARD.encode(proof.finalize().into_bytes());
    Ok([
        ("webhook-id", event.to_owned()),
        ("webhook-timestamp", seconds),
        ("webhook-signature", format!("v1,{proof}")),
    ])
}

/// Takes a message that is due. Whoever created the subscription must still have access, and the
/// message must still say what its records say.
fn claim(tx: &Tx, id: &str) -> Result<Option<Turn>> {
    let now = tx.now();
    let free = tx.exists(
        "SELECT 1 FROM webhook_delivery WHERE delivery_id = ? AND tenant_id = ?
           AND state IN ('pending', 'sending') AND next_attempt_at <= ?
           AND (lease_until IS NULL OR lease_until <= ?)",
        (id, tx.tenant()?, now, now),
    )?;
    if !free {
        return Ok(None);
    }
    // An attempt that nobody finished: the program stopped while it was sending.
    tx.run(
        "UPDATE webhook_attempt SET outcome = 'unknown', completed_at = ?,
            error_code = 'WORKER_INTERRUPTED' WHERE delivery_id = ? AND outcome = 'sending'",
        (now, id),
    )?;
    let (delivery, text) = match delivery::find(tx, id) {
        Ok(found) => found,
        Err(error) if error.is("WEBHOOK_PAYLOAD_INVALID") => {
            return stop(tx, id, State::Dead, "WEBHOOK_PAYLOAD_INVALID").map(|()| None);
        }
        Err(error) => return Err(error),
    };
    let left = ATTEMPTS * (delivery.redrives + 1) - delivery.attempts;
    if left < 1 {
        stop(tx, id, State::Dead, "WORKER_INTERRUPTED")?;
        tx.audit(event("webhook_lease_exhausted", id))?;
        return Ok(None);
    }
    let item = subscription::find(tx, &delivery.subscription_id)?;
    let owner = &item.subscription;
    let allowed = owner.revoked_at.is_none()
        && owner.event_type == delivery.event_type
        && authorized(tx, &owner.created_by, &owner.case_id).is_ok();
    if !allowed {
        return stop(tx, id, State::Cancelled, "WEBHOOK_AUTHORITY_REVOKED").map(|()| None);
    }
    if !plan::allowance(tx)?.notices() {
        return stop(tx, id, State::Cancelled, "PLAN_WITHOUT_NOTICES").map(|()| None);
    }
    let turn = Turn {
        delivery: id.to_owned(),
        tenant: delivery.tenant_id,
        attempt: delivery.attempts + 1,
        left,
        lease: tx.id("lease"),
        event: delivery.event_id,
        url: item.url,
        sealed: item.sealed,
        text,
    };
    tx.run(
        "UPDATE webhook_delivery SET state = 'sending', attempts = ?, lease_token = ?,
            lease_until = ? WHERE delivery_id = ?",
        (turn.attempt, &turn.lease, now + TimeDelta::seconds(PATIENCE), id),
    )?;
    tx.run(
        "INSERT INTO webhook_attempt VALUES (?, ?, ?, ?, NULL, 'sending', NULL, NULL, NULL)",
        (id, turn.attempt, &turn.lease, now),
    )?;
    Ok(Some(turn))
}

fn stop(tx: &Tx, id: &str, state: State, error: &str) -> Result<()> {
    tx.run(
        "UPDATE webhook_delivery SET state = ?, last_error = ?, lease_until = NULL
         WHERE delivery_id = ?",
        (state, error, id),
    )?;
    Ok(())
}

fn complete(tx: &Tx, turn: &Turn, ending: &Ending) -> Result<()> {
    let held = tx.exists(
        "SELECT 1 FROM webhook_delivery WHERE delivery_id = ? AND lease_token = ?
           AND state = 'sending'",
        (&turn.delivery, &turn.lease),
    )?;
    if !held {
        return Ok(());
    }
    let (delivery, _) = delivery::find(tx, &turn.delivery)?;
    let owner = subscription::find(tx, &delivery.subscription_id)?.subscription;
    let allowed =
        owner.revoked_at.is_none() && authorized(tx, &owner.created_by, &owner.case_id).is_ok();
    let state = match (ending.accepted, allowed) {
        (true, _) => State::Delivered,
        (false, false) => State::Cancelled,
        (false, true) if ending.retry && turn.left > 1 => State::Pending,
        (false, true) => State::Dead,
    };
    let error =
        if ending.accepted && !allowed { Some("WEBHOOK_REVOKED_AFTER_SEND") } else { ending.error };
    let outcome = match (ending.accepted, ending.status) {
        (true, _) => Outcome::Accepted,
        (false, Some(_)) => Outcome::Rejected,
        (false, None) => Outcome::Unknown,
    };
    let now = tx.now();
    let tried = usize::try_from((turn.attempt - 1) % ATTEMPTS).unwrap_or_default();
    let wait = WAITS[tried.min(WAITS.len() - 1)];
    tx.run(
        "UPDATE webhook_attempt SET completed_at = ?, outcome = ?, http_status = ?,
            error_code = ?, response_sha256 = ? WHERE delivery_id = ? AND attempt = ?",
        (now, outcome, ending.status, error, &ending.answer, &turn.delivery, turn.attempt),
    )?;
    tx.run(
        "UPDATE webhook_delivery SET state = ?, next_attempt_at = ?, lease_until = NULL,
            last_error = ?, last_http_status = ?, delivered_at = ? WHERE delivery_id = ?",
        (
            state,
            now + TimeDelta::seconds(wait),
            error,
            ending.status,
            ending.accepted.then_some(now),
            &turn.delivery,
        ),
    )?;
    let event = event("webhook_attempt_finished", &turn.delivery)
        .meta("attempt", turn.attempt)
        .meta("state", state)
        .meta("http_status", ending.status)
        .meta("error_code", error);
    tx.audit(event)?;
    Ok(())
}

/// What a test found out.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Tried {
    pub accepted: bool,
    pub status: Option<u16>,
}

/// Sends a signed greeting to the address of a notice at once, to see if it answers. It says
/// nothing about any case and is not kept as a message.
pub async fn try_out(app: &App, actor: &Actor, id: &str) -> Result<Tried> {
    let courier = app.get::<Courier>();
    let (url, secret) = app.db.write(actor, |tx| {
        let tenant = scope(tx)?;
        let (endpoint, url, sealed, ended) = match rule::get(tx, id) {
            Ok(rule) => (rule.endpoint_key, rule.url, rule.sealed, rule.revoked_at),
            Err(_) => {
                let item = subscription::find(tx, id)?;
                let owner = item.subscription;
                (owner.endpoint_key, item.url, item.sealed, owner.revoked_at)
            }
        };
        if ended.is_some() {
            return Err(super::revoked());
        }
        courier.address(tx, &endpoint)?;
        let secret = courier.unseal(tenant, &url, &sealed)?;
        tx.audit(event("webhook_tested", id))?;
        Ok((url, secret))
    })?;
    let text = canonical(&json!({
        "type": "traza.test", "timestamp": At::now().stamp(), "data": {"subscription_id": id}
    }));
    let greeting = format!("evt_{}", &sha256(&text)[..40]);
    let ending = post(courier, &secret, &greeting, &url, &text).await;
    Ok(Tried { accepted: ending.accepted, status: ending.status })
}
