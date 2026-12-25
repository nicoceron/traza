//! Messages about every case of a workspace, for whoever does not want to choose them one by
//! one. A rule subscribes each case the first time that something happens to it.

use traza_access::plan;
use traza_db::{Key, Tx};
use traza_kit::{At, Error, Result, rusqlite::Row};

use super::{
    Topic,
    address::Courier,
    event, missing, scope,
    subscription::{self, Stored, Subscription},
};
use crate::store::READ;

/// Live rules that a workspace may have. Each one uses a place of the ten of every case.
const MOST: i64 = 5;

#[derive(Debug, Clone)]
pub struct Rule {
    pub rule_id: String,
    pub endpoint_key: String,
    pub topic: Topic,
    pub title: String,
    pub created_by: String,
    pub created_at: At,
    pub revoked_at: Option<At>,
    pub(super) url: String,
    pub(super) sealed: String,
}

const COLUMNS: &str =
    "rule_id, endpoint_key, event_type, title, created_by, created_at, revoked_at,
    endpoint_url, sealed_secret";

fn stored(row: &Row) -> traza_kit::rusqlite::Result<Rule> {
    Ok(Rule {
        rule_id: row.get(0)?,
        endpoint_key: row.get(1)?,
        topic: row.get(2)?,
        title: row.get(3)?,
        created_by: row.get(4)?,
        created_at: row.get(5)?,
        revoked_at: row.get(6)?,
        url: row.get(7)?,
        sealed: row.get(8)?,
    })
}

/// Rules of the workspace, the newest first.
pub fn list(tx: &Tx) -> Result<Vec<Rule>> {
    let tenant = scope(tx)?;
    tx.all(
        &format!(
            "SELECT {COLUMNS} FROM webhook_rule WHERE tenant_id = ?
             ORDER BY created_at DESC, rule_id LIMIT 100"
        ),
        [tenant],
        stored,
    )
}

pub fn get(tx: &Tx, id: &str) -> Result<Rule> {
    let tenant = scope(tx)?;
    let sql = format!("SELECT {COLUMNS} FROM webhook_rule WHERE tenant_id = ? AND rule_id = ?");
    tx.one(&sql, (tenant, id), stored)?.ok_or_else(missing)
}

/// Creates a rule and answers its secret, which is only shown once.
pub fn create(
    tx: &Tx,
    courier: &Courier,
    endpoint: &str,
    topic: Topic,
    title: &str,
    key: &Key,
) -> Result<(Rule, String)> {
    let tenant = scope(tx)?;
    tx.require(READ)?;
    let asked = (endpoint, topic, title);
    if tx.done(key, "webhook.rule", &asked)?.is_some() {
        return Err(Error::conflict(
            "WEBHOOK_SECRET_ALREADY_ISSUED",
            "Ese secreto ya se mostró una vez. Si no lo guardaste, retira el aviso y crea otro.",
        ));
    }
    plan::notices(tx)?;
    let live = tx.count(
        "SELECT COUNT(*) FROM webhook_rule WHERE tenant_id = ? AND revoked_at IS NULL",
        [tenant],
    )?;
    if live >= MOST {
        return Err(Error::invalid(
            "WEBHOOK_RULE_LIMIT",
            "Un espacio puede tener hasta cinco avisos sobre todos sus casos.",
        ));
    }
    let address = courier.address(tx, endpoint)?;
    let id = tx.once_id(key, "webhook.rule", &asked, || Ok(tx.id("rule")))?;
    let secret = subscription::secret();
    tx.run(
        "INSERT INTO webhook_rule VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
        (
            &id,
            tenant,
            &address.key,
            &address.url,
            topic,
            title,
            courier.seal(tenant, &address.url, &secret)?,
            tx.principal_id()?,
            tx.now(),
        ),
    )?;
    tx.audit(event("webhook_rule_created", &id).meta("event_type", topic))?;
    Ok((get(tx, &id)?, secret))
}

/// Ends a rule and everything it subscribed.
pub fn revoke(tx: &Tx, id: &str, reason: &str) -> Result<()> {
    let rule = get(tx, id)?;
    if rule.revoked_at.is_some() {
        return Ok(());
    }
    tx.run("UPDATE webhook_rule SET revoked_at = ? WHERE rule_id = ?", (tx.now(), id))?;
    let subscribed: Vec<String> =
        tx.values("SELECT subscription_id FROM webhook_rule_subscription WHERE rule_id = ?", [id])?;
    for subscription in &subscribed {
        subscription::end(tx, subscription)?;
    }
    tx.audit(event("webhook_rule_revoked", id).meta("reason", reason))?;
    Ok(())
}

/// Ends the rules of an address that is no longer there. Their subscriptions end with it.
pub(super) fn end_to(tx: &Tx, endpoint: &str) -> Result<()> {
    tx.run(
        "UPDATE webhook_rule SET revoked_at = ?
         WHERE tenant_id = ? AND endpoint_key = ? AND revoked_at IS NULL",
        (tx.now(), tx.tenant()?, endpoint),
    )?;
    Ok(())
}

/// Subscribes a case to the rules it is still not in.
pub(super) fn follow(tx: &Tx, case: &str, topic: Topic) -> Result<()> {
    let tenant = tx.tenant()?;
    let rules = tx.all(
        &format!(
            "SELECT {COLUMNS} FROM webhook_rule r
             WHERE r.tenant_id = ? AND r.event_type = ? AND r.revoked_at IS NULL
               AND NOT EXISTS (SELECT 1 FROM webhook_rule_subscription s
                   WHERE s.rule_id = r.rule_id AND s.case_id = ?)
             ORDER BY r.created_at, r.rule_id"
        ),
        (tenant, topic, case),
        stored,
    )?;
    for rule in rules {
        if subscription::full(tx, case)? {
            break;
        }
        let item = Stored {
            subscription: Subscription {
                subscription_id: tx.id("hook"),
                tenant_id: tenant.into(),
                case_id: case.into(),
                endpoint_key: rule.endpoint_key,
                title: rule.title,
                created_by: rule.created_by,
                created_at: tx.now(),
                revoked_at: None,
                event_type: topic,
            },
            url: rule.url,
            sealed: rule.sealed,
        };
        subscription::insert(tx, &item)?;
        tx.run(
            "INSERT INTO webhook_rule_subscription VALUES (?, ?, ?)",
            (&item.subscription.subscription_id, &rule.rule_id, case),
        )?;
    }
    Ok(())
}
