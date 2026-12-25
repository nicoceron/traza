//! Sessions of people. The browser keeps a random token and the database only its digest, so a
//! copy of the database opens nothing.

use http::{HeaderMap, HeaderValue};
use subtle::ConstantTimeEq;
use traza_db::{Event, Pepper, Tx};
use traza_kit::{At, Error, Result, sha256};
use traza_web::{SESSION_COOKIES, cookie};
use url::Url;

use crate::link;

/// How long a session lasts. Using it does not extend it.
pub(crate) const HOURS: i64 = 8;
/// Sessions a person keeps when a new one opens.
const KEPT: usize = 4;

/// How someone proved who they are, which decides where their session is kept.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Door {
    Provider,
    Link,
}

impl Door {
    const ALL: [Self; 2] = [Self::Provider, Self::Link];

    const fn table(self) -> &'static str {
        match self {
            Self::Provider => "identity_customer_session",
            Self::Link => "identity_entry_session",
        }
    }
}

#[derive(Debug, Clone)]
pub(crate) struct Session {
    pub principal: String,
    pub tenant: String,
    /// Token that programs using the browser session send back with every change.
    pub csrf: String,
    pub expires_at: At,
    pub door: Door,
}

/// Opens a session for the person this transaction acts as, and returns the token for their
/// browser. It is always a new token, so one planted earlier in the browser is worth nothing.
pub(crate) fn open(tx: &Tx, door: Door) -> Result<String> {
    let (principal, tenant) = (tx.principal_id()?, tx.tenant()?);
    let mut open: Vec<(At, String, Door)> = Vec::new();
    for door in Door::ALL {
        open.extend(tx.all(
            &format!(
                "SELECT created_at, token_hash FROM {} WHERE principal_id = ? AND revoked_at IS NULL",
                door.table()
            ),
            [principal],
            |row| Ok((row.get(0)?, row.get(1)?, door)),
        )?);
    }
    open.sort_by_key(|(created, ..)| std::cmp::Reverse(*created));
    for (_, hash, door) in open.iter().skip(KEPT) {
        close(tx, *door, hash)?;
    }
    let token = Pepper::token();
    let expires = tx.now() + chrono::TimeDelta::hours(HOURS);
    tx.run(
        &format!("INSERT INTO {} VALUES (?, ?, ?, ?, ?, ?, NULL)", door.table()),
        (sha256(&token), principal, tenant, Pepper::token(), tx.now(), expires),
    )?;
    tx.audit(event("identity_session_created", principal).meta("expires_at", expires.stamp()))?;
    Ok(token)
}

/// The session behind a token, if it still lets someone in.
pub(crate) fn find(tx: &Tx, token: &str) -> Result<Option<Session>> {
    if !(40..=128).contains(&token.len()) {
        return Ok(None);
    }
    let hash = sha256(token);
    for door in Door::ALL {
        let found = tx.one(
            &format!(
                "SELECT s.principal_id, s.tenant_id, s.csrf_token, s.expires_at FROM {} s
                 JOIN identity_principal p ON p.principal_id = s.principal_id
                 JOIN identity_tenant t ON t.tenant_id = s.tenant_id
                 WHERE s.token_hash = ? AND s.revoked_at IS NULL AND p.active = 1
                   AND p.tenant_id = s.tenant_id AND t.status = 'active'",
                door.table()
            ),
            [&hash],
            |row| {
                Ok(Session {
                    principal: row.get(0)?,
                    tenant: row.get(1)?,
                    csrf: row.get(2)?,
                    expires_at: row.get(3)?,
                    door,
                })
            },
        )?;
        if let Some(session) = found {
            return Ok(Some(session).filter(|session| session.expires_at > tx.now()));
        }
    }
    Ok(None)
}

/// Ends the session of one browser. Ending it again, or one that expired, changes nothing.
pub(crate) fn end(tx: &Tx, token: &str) -> Result<()> {
    let Some(session) = find(tx, token)? else { return Ok(()) };
    let hash = sha256(token);
    for door in Door::ALL {
        close(tx, door, &hash)?;
    }
    let own = tx.as_person(&session.principal, &session.tenant)?;
    own.audit(event("identity_session_revoked", &session.principal))?;
    Ok(())
}

/// Ends every session of a person, wherever it is open.
pub(crate) fn end_all(tx: &Tx, principal: &str) -> Result<()> {
    for door in Door::ALL {
        tx.run(
            &format!(
                "UPDATE {} SET revoked_at = ? WHERE principal_id = ? AND revoked_at IS NULL",
                door.table()
            ),
            (tx.now(), principal),
        )?;
    }
    Ok(())
}

/// Ends every session of whoever asks, and the links to enter that they have not used.
pub(crate) fn end_own(tx: &Tx) -> Result<()> {
    let person = tx.principal_id()?;
    end_all(tx, person)?;
    link::withdraw(tx, person)?;
    tx.audit(event("identity_session_revoked", person).meta("every", true))?;
    Ok(())
}

fn close(tx: &Tx, door: Door, hash: &str) -> Result<()> {
    tx.run(
        &format!(
            "UPDATE {} SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
            door.table()
        ),
        (tx.now(), hash),
    )?;
    Ok(())
}

/// An event in the history of people and their access.
pub(crate) fn event(kind: &str, about: &str) -> Event {
    Event::new(kind, "membership:manage", "identity", about).reason("customer_identity")
}

/// Refuses a change that does not carry the token of its own session. A page of another site
/// can make a browser send the cookie, but it cannot read this token.
pub(crate) fn check_csrf(session: &Session, headers: &HeaderMap) -> Result<()> {
    let sent = headers.get("x-csrf-token").map(HeaderValue::as_bytes).unwrap_or_default();
    if session.csrf.as_bytes().ct_eq(sent).into() {
        return Ok(());
    }
    Err(Error::forbidden(
        "SESSION_CSRF_INVALID",
        "La solicitud no trae la clave de tu sesión. Recarga la página e intenta de nuevo.",
    ))
}

/// Name of a cookie that must not travel without https when the installation has it. The
/// `__Host-` prefix also keeps other sites of the same domain from planting one.
fn name(origin: &Url, secure: &'static str, plain: &'static str) -> &'static str {
    if origin.scheme() == "https" { secure } else { plain }
}

fn set(origin: &Url, name: &str, value: &str, seconds: i64) -> HeaderValue {
    let secure = if origin.scheme() == "https" { "; Secure" } else { "" };
    let text = format!("{name}={value}; Path=/; Max-Age={seconds}{secure}; HttpOnly; SameSite=Lax");
    HeaderValue::from_str(&text).unwrap_or(HeaderValue::from_static(""))
}

/// The cookie of a session or of a sign-in on its way.
#[derive(Debug, Clone, Copy)]
pub(crate) enum Jar {
    Session,
    SignIn,
}

impl Jar {
    fn name(self, origin: &Url) -> &'static str {
        match self {
            Self::Session => name(origin, SESSION_COOKIES[0], SESSION_COOKIES[1]),
            Self::SignIn => name(origin, "__Host-cpdi-oauth", "traza-oauth"),
        }
    }

    pub fn read(self, origin: &Url, headers: &HeaderMap) -> Option<String> {
        cookie(headers, self.name(origin)).filter(|value| !value.is_empty()).map(str::to_owned)
    }

    pub fn keep(self, origin: &Url, value: &str, seconds: i64) -> HeaderValue {
        set(origin, self.name(origin), value, seconds)
    }

    pub fn clear(self, origin: &Url) -> HeaderValue {
        set(origin, self.name(origin), "", 0)
    }
}

/// How long a browser keeps the cookie of a session.
pub(crate) const SECONDS: i64 = HOURS * 3600;
