//! One-time links, for installations without a sign-in provider. Whoever opens a link first gets
//! in as the person it was made for, so it has to reach that person alone.

use chrono::TimeDelta;
use traza_db::{Actor, Db, Pepper, Tx};
use traza_kit::{At, Error, Result, sha256, text::fold};

use crate::{
    local::OWNER,
    session::{self, Door, event},
    workspace,
};

/// A link printed on the server is used at once.
const ON_SERVER: i64 = 1;
/// One sent to someone else has to wait until they read it.
const SENT: i64 = 24;

/// Creates a link for a person of this installation, found by identifier or by name, and
/// returns its path. An empty text means its owner. The link lasts one hour.
pub fn issue(db: &Db, person: &str) -> Result<String> {
    db.write(&Actor::system("entry-link"), |tx| {
        let (principal, tenant) = who(tx, person.trim())?;
        write(&tx.as_system(&tenant)?, &principal, ON_SERVER)
    })
}

fn who(tx: &Tx, person: &str) -> Result<(String, String)> {
    let person = if person.is_empty() { OWNER } else { person };
    let everyone = tx.all(
        "SELECT p.principal_id, p.tenant_id, COALESCE(n.display_name, m.email, p.principal_id)
         FROM identity_principal p
         JOIN identity_tenant t ON t.tenant_id = p.tenant_id AND t.status = 'active'
         LEFT JOIN identity_person n ON n.principal_id = p.principal_id
         LEFT JOIN identity_membership m ON m.principal_id = p.principal_id
         WHERE p.active = 1 AND p.principal_type = 'user' ORDER BY p.principal_id",
        [],
        |row| Ok([row.get::<_, String>(0)?, row.get(1)?, row.get(2)?]),
    )?;
    let named: Vec<_> = match everyone.iter().find(|[id, ..]| id == person) {
        Some(exact) => vec![exact],
        None => everyone.iter().filter(|[.., name]| fold(name) == fold(person)).collect(),
    };
    match named[..] {
        [[id, tenant, _]] => Ok((id.clone(), tenant.clone())),
        [] => Err(Error::missing(
            "NOT_FOUND",
            format!("Nadie con acceso se llama {person} en esta instalación."),
        )),
        _ => {
            let ids: Vec<_> = named.iter().map(|[id, ..]| id.as_str()).collect();
            Err(Error::conflict(
                "PERSON_AMBIGUOUS",
                format!("Hay varias personas con ese nombre. Usa uno de estos: {}", ids.join(", ")),
            ))
        }
    }
}

/// Creates a link to send to someone. The caller already checked who may ask for it.
pub(crate) fn send(tx: &Tx, principal: &str) -> Result<String> {
    write(tx, principal, SENT)
}

fn write(tx: &Tx, principal: &str, hours: i64) -> Result<String> {
    withdraw(tx, principal)?;
    let token = Pepper::token();
    let expires = tx.now() + TimeDelta::hours(hours);
    tx.run(
        "INSERT INTO identity_entry_link (token_hash, principal_id, created_by, created_at, expires_at)
         VALUES (?, ?, ?, ?, ?)",
        (sha256(&token), principal, tx.principal_id()?, tx.now(), expires),
    )?;
    tx.audit(event("identity_entry_link_created", principal).meta("expires_at", expires.stamp()))?;
    Ok(format!("/entrar?enlace={token}"))
}

/// Retires the links of a person that nobody has used.
pub(crate) fn withdraw(tx: &Tx, principal: &str) -> Result<()> {
    tx.run(
        "UPDATE identity_entry_link SET revoked_at = ?
         WHERE principal_id = ? AND used_at IS NULL AND revoked_at IS NULL",
        (tx.now(), principal),
    )?;
    Ok(())
}

/// Retires the links that someone made for others and nobody has used.
pub(crate) fn withdraw_made_by(tx: &Tx, person: &str) -> Result<()> {
    tx.run(
        "UPDATE identity_entry_link SET revoked_at = ?
         WHERE created_by = ? AND used_at IS NULL AND revoked_at IS NULL",
        (tx.now(), person),
    )?;
    Ok(())
}

pub(crate) struct Entry {
    pub principal: String,
    pub tenant: String,
    pub name: String,
    pub workspace: String,
}

pub(crate) fn invalid() -> Error {
    Error::unauthorized(
        "LINK_INVALID",
        "El enlace venció o ya se usó. Pide otro a quien administra esta instalación.",
    )
}

/// Who a link lets in, for the page that asks before using it.
pub(crate) fn preview(tx: &Tx, token: &str) -> Result<Entry> {
    let (principal, tenant, expires) = tx
        .one(
            "SELECT l.principal_id, p.tenant_id, l.expires_at FROM identity_entry_link l
             JOIN identity_principal p ON p.principal_id = l.principal_id AND p.active = 1
             JOIN identity_tenant t ON t.tenant_id = p.tenant_id AND t.status = 'active'
             WHERE l.token_hash = ? AND l.used_at IS NULL AND l.revoked_at IS NULL",
            [sha256(token)],
            |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?, row.get::<_, At>(2)?)),
        )?
        .ok_or_else(invalid)?;
    if expires <= tx.now() {
        return Err(invalid());
    }
    Ok(Entry {
        name: tx.name_of(&principal)?,
        workspace: workspace::name(tx, &tenant)?,
        principal,
        tenant,
    })
}

/// Uses a link up and opens a session for its person.
pub(crate) fn enter(tx: &Tx, token: &str) -> Result<String> {
    let entry = preview(tx, token)?;
    tx.run_one(
        "UPDATE identity_entry_link SET used_at = ? WHERE token_hash = ? AND used_at IS NULL",
        (tx.now(), sha256(token)),
        || Error::internal("the link changed inside its own transaction"),
    )?;
    let own = tx.as_person(&entry.principal, &entry.tenant)?;
    own.audit(event("identity_entry_link_used", &entry.principal))?;
    session::open(&own, Door::Link)
}
