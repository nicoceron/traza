//! Which system receives the messages about which case.

use base64::{Engine, engine::general_purpose::STANDARD};
use rand::RngExt;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_access::plan;
use traza_db::{Key, Tx};
use traza_kit::{At, Check, Error, Result, Rule, Str, canonical, rule, rusqlite::Row};

use super::{
    Receipt, Topic,
    address::{Courier, named},
    event, missing, scope,
};
use crate::{portfolio::Short, store::READ};

/// Live subscriptions that one case may have.
pub(super) const PER_CASE: i64 = 10;

/// Start of every secret, as the Standard Webhooks libraries expect it.
pub(super) const SECRET: &str = "whsec_";

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Create {
    pub case_id: Short,
    pub endpoint_key: Str<1, 64>,
    pub title: Short,
    /// Whoever creates it knows that the secret is shown only once.
    pub acknowledged: bool,
    #[serde(default)]
    pub event_type: Topic,
}

impl Check for Create {
    fn check(&self) -> Result<(), Rule> {
        rule!(named(&self.endpoint_key), "WEBHOOK_ENDPOINT_KEY_INVALID", "endpoint_key");
        rule!(self.acknowledged, "WEBHOOK_ACKNOWLEDGEMENT_REQUIRED", "acknowledged");
        Ok(())
    }
}

/// Why somebody retires a subscription or sends a message again.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Reason {
    pub reason: Str<10, 1000>,
}

traza_kit::unchecked!(Reason);

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Subscription {
    pub subscription_id: String,
    pub tenant_id: String,
    pub case_id: String,
    pub endpoint_key: String,
    pub title: String,
    pub created_by: String,
    pub created_at: At,
    #[serde(default)]
    pub revoked_at: Option<At>,
    #[serde(default)]
    pub event_type: Topic,
}

/// A subscription with what is needed to send its messages.
#[derive(Debug, Clone)]
pub(super) struct Stored {
    pub subscription: Subscription,
    pub url: String,
    pub sealed: String,
}

const COLUMNS: &str = "s.payload_json, s.revoked_at, s.endpoint_url, s.sealed_secret";

fn stored(row: &Row) -> traza_kit::rusqlite::Result<(String, Option<At>, String, String)> {
    Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?))
}

fn read((text, revoked_at, url, sealed): (String, Option<At>, String, String)) -> Result<Stored> {
    let subscription: Subscription = serde_json::from_str(&text)?;
    Ok(Stored { subscription: Subscription { revoked_at, ..subscription }, url, sealed })
}

/// One subscription of the workspace, for the program itself.
pub(super) fn find(tx: &Tx, id: &str) -> Result<Stored> {
    let row = tx.one(
        &format!(
            "SELECT {COLUMNS} FROM webhook_subscription s
             WHERE s.tenant_id = ? AND s.subscription_id = ?"
        ),
        (tx.tenant()?, id),
        stored,
    )?;
    read(row.ok_or_else(missing)?)
}

/// Live subscriptions of a case to one kind of message.
pub(super) fn live(tx: &Tx, case: &str, topic: Topic) -> Result<Vec<Stored>> {
    let rows = tx.all(
        &format!(
            "SELECT {COLUMNS} FROM webhook_subscription s
             WHERE s.tenant_id = ? AND s.case_id = ? AND s.revoked_at IS NULL
             ORDER BY s.subscription_id"
        ),
        (tx.tenant()?, case),
        stored,
    )?;
    let mut live = rows.into_iter().map(read).collect::<Result<Vec<_>>>()?;
    live.retain(|item| item.subscription.event_type == topic);
    Ok(live)
}

pub fn get(tx: &Tx, id: &str) -> Result<Subscription> {
    scope(tx)?;
    find(tx, id).map(|item| item.subscription)
}

pub fn list(tx: &Tx, after: &str, limit: usize) -> Result<Vec<Subscription>> {
    let tenant = scope(tx)?;
    let rows = tx.all(
        &format!(
            "SELECT {COLUMNS} FROM webhook_subscription s
             WHERE s.tenant_id = ? AND s.subscription_id > ? ORDER BY s.subscription_id LIMIT ?"
        ),
        (tenant, after, limit as i64),
        stored,
    )?;
    rows.into_iter().map(|row| read(row).map(|item| item.subscription)).collect()
}

/// Subscriptions that somebody made one by one, the newest first. The ones that a rule made are
/// told as part of it.
pub fn chosen(tx: &Tx, limit: usize) -> Result<Vec<Subscription>> {
    let tenant = scope(tx)?;
    let rows = tx.all(
        &format!(
            "SELECT {COLUMNS} FROM webhook_subscription s
             WHERE s.tenant_id = ? AND NOT EXISTS (SELECT 1 FROM webhook_rule_subscription r
                 WHERE r.subscription_id = s.subscription_id)
             ORDER BY s.revoked_at IS NOT NULL, s.rowid DESC LIMIT ?"
        ),
        (tenant, limit as i64),
        stored,
    )?;
    rows.into_iter().map(|row| read(row).map(|item| item.subscription)).collect()
}

/// The rule that made a subscription, if one did.
pub fn rule_of(tx: &Tx, id: &str) -> Result<Option<String>> {
    tx.value("SELECT rule_id FROM webhook_rule_subscription WHERE subscription_id = ?", [id])
}

/// A new secret, in the form that whoever verifies the messages pastes into their code.
pub(super) fn secret() -> String {
    let mut key = [0_u8; 32];
    rand::rng().fill(&mut key);
    format!("{SECRET}{}", STANDARD.encode(key))
}

pub(super) fn full(tx: &Tx, case: &str) -> Result<bool> {
    let live = tx.count(
        "SELECT COUNT(*) FROM webhook_subscription
         WHERE tenant_id = ? AND case_id = ? AND revoked_at IS NULL",
        (tx.tenant()?, case),
    )?;
    Ok(live >= PER_CASE)
}

pub(super) fn insert(tx: &Tx, item: &Stored) -> Result<()> {
    let subscription = &item.subscription;
    tx.run(
        "INSERT INTO webhook_subscription VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)",
        (
            &subscription.subscription_id,
            &subscription.tenant_id,
            &subscription.case_id,
            &subscription.created_by,
            &subscription.endpoint_key,
            &item.url,
            &item.sealed,
            canonical(subscription),
        ),
    )?;
    Ok(())
}

/// Subscribes one address to the messages about a case. Its secret is only answered here.
pub fn create(
    tx: &Tx,
    courier: &Courier,
    body: &Create,
    key: &Key,
) -> Result<(Subscription, String)> {
    let tenant = scope(tx)?;
    tx.require(READ)?;
    traza_cases::folder::visible(tx, &body.case_id)?;
    let mut asked = json!(body);
    // Before there was more than one kind of message, commands did not say which.
    if let (Topic::Revision, Some(fields)) = (body.event_type, asked.as_object_mut()) {
        fields.remove("event_type");
    }
    let receipt = Receipt::new(key, "create", &asked);
    if receipt.answer::<Subscription>(tx)?.is_some() {
        return Err(Error::conflict(
            "WEBHOOK_SECRET_ALREADY_ISSUED",
            "Ese secreto ya se mostró una vez. Si no lo guardaste, retira el aviso y crea otro.",
        ));
    }
    plan::notices(tx)?;
    let address = courier.address(tx, &body.endpoint_key)?;
    if full(tx, &body.case_id)? {
        return Err(Error::invalid(
            "WEBHOOK_SUBSCRIPTION_LIMIT",
            "Un caso puede tener hasta diez avisos activos. Retira uno antes de crear otro.",
        ));
    }
    let secret = secret();
    let item = Stored {
        subscription: Subscription {
            subscription_id: tx.id("hook"),
            tenant_id: tenant.into(),
            case_id: body.case_id.to_string(),
            endpoint_key: address.key.clone(),
            title: body.title.to_string(),
            created_by: tx.principal_id()?.into(),
            created_at: tx.now(),
            revoked_at: None,
            event_type: body.event_type,
        },
        sealed: courier.seal(tenant, &address.url, &secret)?,
        url: address.url,
    };
    insert(tx, &item)?;
    tx.audit(event("webhook_created", &item.subscription.subscription_id))?;
    receipt.keep(tx, &item.subscription)?;
    Ok((item.subscription, secret))
}

/// Ends a subscription. A message that was being sent keeps its real outcome.
pub(super) fn end(tx: &Tx, id: &str) -> Result<()> {
    tx.run(
        "UPDATE webhook_subscription SET revoked_at = COALESCE(revoked_at, ?)
         WHERE tenant_id = ? AND subscription_id = ?",
        (tx.now(), tx.tenant()?, id),
    )?;
    tx.run(
        "UPDATE webhook_delivery SET state = 'cancelled', last_error = 'WEBHOOK_REVOKED'
         WHERE subscription_id = ? AND state = 'pending'",
        [id],
    )?;
    Ok(())
}

/// Ends everything that goes to an address that is no longer there.
pub(super) fn end_to(tx: &Tx, endpoint: &str) -> Result<()> {
    let live: Vec<String> = tx.values(
        "SELECT subscription_id FROM webhook_subscription
         WHERE tenant_id = ? AND endpoint_key = ? AND revoked_at IS NULL",
        (tx.tenant()?, endpoint),
    )?;
    live.iter().try_for_each(|id| end(tx, id))
}

pub fn revoke(tx: &Tx, id: &str, reason: &str, key: &Key) -> Result<Subscription> {
    get(tx, id)?;
    let receipt = Receipt::new(key, "revoke", &[id, reason]);
    if let Some(done) = receipt.answer(tx)? {
        return Ok(done);
    }
    end(tx, id)?;
    tx.audit(event("webhook_revoked", id).meta("reason", reason))?;
    let subscription = get(tx, id)?;
    receipt.keep(tx, &subscription)?;
    Ok(subscription)
}
