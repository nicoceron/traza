//! The keys of a connection. A program gets one that lasts an hour and another to renew it, which
//! changes every time. The database only keeps their digests.

use chrono::TimeDelta;
use traza_db::{Actor, Pepper, Tx, looking};
use traza_kit::{At, Error, Result, sha256};
use traza_web::{App, Through, Via, Viewer};

use super::{Connection, ask::Asked, client::Client, close, oauth::Refusal, one, pace, room};
use crate::{plan, session, workspace};

const ACCESS: &str = "traza_at_";
const REFRESH: &str = "traza_rt_";
const KEY: &str = "traza_key_";

/// Seconds that a program can ask with a key before renewing it.
pub(super) const SECONDS: i64 = 3600;
/// Days without use after which a program has to be connected again.
const DAYS: i64 = 60;
/// A program with several windows open can renew twice at once. After these seconds, a key that
/// comes back is one that somebody copied.
const GRACE: i64 = 30;

/// What a program goes away with.
pub(super) struct Tokens {
    pub access: String,
    pub refresh: String,
    pub writes: bool,
}

/// Whether a key is one of these, and not one of the workspace.
pub(crate) fn ours(token: &str) -> bool {
    token.starts_with(ACCESS) || token.starts_with(KEY)
}

fn save(tx: &Tx, connection: &str, kind: &str, prefix: &str, until: At) -> Result<String> {
    let token = format!("{prefix}{}", Pepper::token());
    tx.run(
        "INSERT INTO connection_token VALUES (?, ?, ?, ?, ?, NULL)",
        (sha256(&token), connection, kind, tx.now(), until),
    )?;
    Ok(token)
}

fn issue(tx: &Tx, connection: &str, writes: bool) -> Result<Tokens> {
    let (hour, days) = (TimeDelta::seconds(SECONDS), TimeDelta::days(DAYS));
    Ok(Tokens {
        access: save(tx, connection, "access", ACCESS, tx.now() + hour)?,
        refresh: save(tx, connection, "refresh", REFRESH, tx.now() + days)?,
        writes,
    })
}

type Granted = Result<std::result::Result<Tokens, Refusal>>;

/// A connection, with what it still has to prove.
struct Held {
    connection: String,
    client: Option<String>,
    writes: bool,
    used: Option<At>,
}

impl Held {
    fn is_of(&self, client: &Client) -> bool {
        self.client.as_deref() == Some(client.id.as_str())
    }
}

/// Changes the code that a person sent with their yes for the first keys. A code that comes back
/// is one that somebody copied, so the connection ends.
pub(super) fn first(
    tx: &Tx,
    client: &Client,
    code: &str,
    back: Option<&str>,
    verifier: &str,
) -> Granted {
    let sql = "SELECT k.connection_id, c.client_id, c.writes, k.used_at, k.challenge, k.redirect
               FROM connection_code k JOIN connection c ON c.connection_id = k.connection_id
               WHERE k.code_hash = ? AND k.expires_at > ? AND c.ended_at IS NULL";
    let found = tx.one(sql, (sha256(code), tx.now()), |row| {
        let held = Held {
            connection: row.get(0)?,
            client: row.get(1)?,
            writes: row.get(2)?,
            used: row.get(3)?,
        };
        Ok((held, row.get::<_, String>(4)?, row.get::<_, String>(5)?))
    })?;
    let Some((held, challenge, kept)) = found.filter(|(held, ..)| held.is_of(client)) else {
        return Ok(Err(Refusal::grant("The code expired or does not exist.")));
    };
    if held.used.is_some() {
        close(tx, &held.connection)?;
        return Ok(Err(Refusal::grant("The code was already used. The connection ended.")));
    }
    let redirect_ok = if kept.is_empty() {
        // redirect_uri was omitted at /authorize (single registered URI only):
        // allow omission at /token, or an exact match to that sole registered URI.
        back.is_none()
            || (client.addresses().len() == 1 && back == Some(client.addresses()[0].as_str()))
    } else {
        // redirect_uri was sent at /authorize: must be present and byte-identical.
        back == Some(kept.as_str())
    };
    if !redirect_ok || !Asked::proven(&challenge, verifier) {
        return Ok(Err(Refusal::grant("The code does not match redirect_uri or code_verifier.")));
    }
    let sql = "UPDATE connection_code SET used_at = ? WHERE code_hash = ?";
    tx.run(sql, (tx.now(), sha256(code)))?;
    issue(tx, &held.connection, held.writes).map(Ok)
}

/// Changes the keys of a program for new ones.
pub(super) fn renew(tx: &Tx, client: &Client, token: &str) -> Granted {
    let sql = "SELECT t.connection_id, c.client_id, c.writes, t.used_at
               FROM connection_token t JOIN connection c ON c.connection_id = t.connection_id
               WHERE t.token_hash = ? AND t.kind = 'refresh' AND t.expires_at > ?
                 AND c.ended_at IS NULL";
    let held = tx.one(sql, (sha256(token), tx.now()), |row| {
        Ok(Held {
            connection: row.get(0)?,
            client: row.get(1)?,
            writes: row.get(2)?,
            used: row.get(3)?,
        })
    })?;
    let Some(held) = held.filter(|held| held.is_of(client)) else {
        return Ok(Err(Refusal::grant("The refresh token expired or the person disconnected.")));
    };
    match held.used {
        Some(at) if tx.now() - at > TimeDelta::seconds(GRACE) => {
            close(tx, &held.connection)?;
            return Ok(Err(Refusal::grant("The refresh token was reused. The connection ended.")));
        }
        Some(_) => {}
        None => {
            let sql = "UPDATE connection_token SET used_at = ? WHERE token_hash = ?";
            tx.run(sql, (tx.now(), sha256(token)))?;
        }
    }
    issue(tx, &held.connection, held.writes).map(Ok)
}

/// Forgets a key that a program gives back. The one to renew takes the connection with it.
pub(super) fn give_back(tx: &Tx, client: Option<&Client>, token: &str) -> Result<()> {
    let sql = "SELECT t.connection_id, t.kind, c.client_id, c.tenant_id, c.principal_id, c.name
               FROM connection_token t JOIN connection c ON c.connection_id = t.connection_id
               WHERE t.token_hash = ? AND t.kind IN ('access', 'refresh')";
    let found = tx.one(sql, [sha256(token)], |row| {
        let who: (String, String, String) = (row.get(3)?, row.get(4)?, row.get(5)?);
        Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?, row.get::<_, String>(2)?, who))
    })?;
    let Some((connection, kind, owner, (tenant, person, name))) = found else { return Ok(()) };
    if client.is_some_and(|client| client.id != owner) {
        return Ok(());
    }
    if kind == "access" {
        tx.run("DELETE FROM connection_token WHERE token_hash = ?", [sha256(token)])?;
        return Ok(());
    }
    if close(tx, &connection)? {
        let system = tx.as_system(&tenant)?;
        system.audit(session::event("program_disconnected", &person).meta("program", name))?;
    }
    Ok(())
}

/// Makes a key for a program of the person who asks, and returns it. Nobody can see it again.
pub(crate) fn key(tx: &Tx, name: &str, writes: bool, days: i64) -> Result<(Connection, String)> {
    plan::assistant(tx)?;
    room(tx)?;
    let (id, now) = (tx.id("connection"), tx.now());
    tx.run(
        "INSERT INTO connection VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, NULL)",
        (&id, tx.tenant()?, tx.principal_id()?, name, writes, now),
    )?;
    let token = save(tx, &id, "key", KEY, now + TimeDelta::days(days))?;
    tx.audit(
        session::event("program_connected", tx.principal_id()?)
            .meta("program", name)
            .meta("writes", writes)
            .meta("key", true),
    )?;
    Ok((one(tx, &id)?, token))
}

fn invalid() -> Error {
    Error::unauthorized("UNAUTHORIZED", "La clave no existe, venció o fue revocada.")
}

/// Who a key acts for, and through which program.
pub(crate) fn identify(app: &App, token: &str, trace: &str) -> Result<Viewer> {
    let (viewer, connection) = app.db.read(&Actor::public(trace), |tx| viewer(tx, token))?;
    pace(app, &connection)?;
    Ok(viewer)
}

fn viewer(tx: &Tx, token: &str) -> Result<(Viewer, String)> {
    let sql = "SELECT c.connection_id, c.tenant_id, c.principal_id, c.name, c.writes
               FROM connection_token t JOIN connection c ON c.connection_id = t.connection_id
               JOIN identity_tenant w ON w.tenant_id = c.tenant_id AND w.status = 'active'
               JOIN identity_principal p ON p.principal_id = c.principal_id AND p.active = 1
               WHERE t.token_hash = ? AND t.kind IN ('access', 'key') AND t.expires_at > ?
                 AND c.ended_at IS NULL";
    let found = tx.one(sql, (sha256(token), tx.now()), |row| {
        let who: (String, String, String) = (row.get(0)?, row.get(1)?, row.get(2)?);
        Ok((who, row.get::<_, String>(3)?, row.get::<_, bool>(4)?))
    })?;
    let ((connection, tenant, person), program, writes) = found.ok_or_else(invalid)?;
    let own = tx.as_person(&person, &tenant)?;
    let principal = own.principal()?;
    let held = &principal.permissions;
    let viewer = Viewer {
        principal: person.clone(),
        name: own.name_of(&person)?,
        email: tx
            .value("SELECT email FROM identity_membership WHERE principal_id = ?", [&person])?,
        workspace: workspace::name(&own, &tenant)?,
        roles: principal.roles.clone(),
        permissions: if writes { held.clone() } else { looking(held) },
        tenant: Some(tenant),
        via: Via::Bearer,
        csrf: None,
        suspended: false,
        news: None,
        through: Some(Through { connection: Some(connection.clone()), program, reads: !writes }),
    };
    Ok((viewer, connection))
}
