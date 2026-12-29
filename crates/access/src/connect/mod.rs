//! Programs that act for a person, such as the AI assistant that they already use. A connection
//! belongs to one person in one workspace, does at most what they can do, and ends when they say.
//!
//! A program asks for one with OAuth 2.1 and gets keys that change by themselves. A person can
//! also make a key by hand, for a program that knows nothing about that.

mod activity;
mod ask;
mod client;
mod oauth;
mod token;

use std::time::Duration;

use chrono::TimeDelta;
use serde::Serialize;
use traza_db::{Row, Tx, rusqlite};
use traza_kit::{At, Error, Result};
use traza_net::{Outbound, Partner};
use traza_web::{App, Config, Viewer, limits::SlidingWindow};

use crate::session;

pub use activity::Deeds;
pub(crate) use activity::{Filter, Use, hears, recent, used};
pub(crate) use ask::{Asked, CONSENT, allow, named, pending, refuse};
pub(crate) use client::{Client, here};
pub(crate) use oauth::routes;
pub(crate) use token::{identify, key, ours};

/// Keys and programs that one person may have working at the same time.
const LIMIT: i64 = 20;

/// How much programs may ask, and how they are reached.
pub(crate) struct Limits {
    /// What one connection or key may ask in a minute.
    calls: SlidingWindow,
    /// Programs that may say who they are from one place in an hour, by registering here and by
    /// publishing a document.
    registered: SlidingWindow,
    published: SlidingWindow,
    outbound: Outbound,
}

impl Limits {
    pub fn new(cfg: &Config) -> Result<Self> {
        let hourly = |limit| SlidingWindow::new(limit, Duration::from_secs(3600));
        Ok(Self {
            calls: SlidingWindow::per_minute(120),
            registered: hourly(10),
            published: hourly(60),
            outbound: Outbound::new(Partner::is_loopback(&cfg.origin))?,
        })
    }
}

/// Counts one request of a connection or key. On a computer of one person nobody counts them.
pub(crate) fn pace(app: &App, who: &str) -> Result<()> {
    if app.cfg.local() { Ok(()) } else { app.get::<Limits>().calls.check(who) }
}

/// Addresses of the API that no program may use to change something, and the page where a person
/// does it. A program that could make keys would outlive the end of its connection.
const BY_HAND: [(&str, &str); 4] = [
    ("/v1/service-accounts", "/integrations"),
    ("/v1/service-accounts/{}/renew", "/integrations"),
    ("/v1/lifecycle/workspace/offboard", "/ajustes/espacio"),
    ("/v1/billing/portal", "/suscripcion"),
];

/// Refuses to a program what only a person decides.
pub(crate) fn by_hand(app: &App, viewer: &Viewer, path: &str) -> Result<()> {
    let page = BY_HAND.iter().find(|(address, _)| match address.split_once("{}") {
        Some((start, end)) => path.starts_with(start) && path.ends_with(end),
        None => path == *address,
    });
    let Some((_, page)) = page.filter(|_| viewer.by_program()) else { return Ok(()) };
    let page = app.cfg.link(page);
    Err(Error::forbidden("PERSON_REQUIRED", format!("Esto solo lo hace una persona, en {page}."))
        .with("page", page))
}

/// A program connected to someone's account, or a key that they made.
#[derive(Debug, Clone, Serialize)]
pub(crate) struct Connection {
    pub id: String,
    pub person: String,
    pub name: String,
    /// The site that the program says is its own.
    pub site: Option<String>,
    /// Whether the person made it by hand.
    pub key: bool,
    pub writes: bool,
    pub created_at: At,
    pub used_at: Option<At>,
    /// When a key stops working. A connection that is used goes on.
    pub expires_at: Option<At>,
}

const COLUMNS: &str = "c.connection_id, c.principal_id, c.name, o.site, c.client_id IS NULL,
    c.writes, c.created_at, c.used_at, (SELECT max(t.expires_at) FROM connection_token t
        WHERE t.connection_id = c.connection_id AND t.kind = 'key')
    FROM connection c LEFT JOIN oauth_client o ON o.client_id = c.client_id";

fn read(row: &Row<'_>) -> rusqlite::Result<Connection> {
    Ok(Connection {
        id: row.get(0)?,
        person: row.get(1)?,
        name: row.get(2)?,
        site: row.get(3)?,
        key: row.get(4)?,
        writes: row.get(5)?,
        created_at: row.get(6)?,
        used_at: row.get(7)?,
        expires_at: row.get(8)?,
    })
}

/// Whether someone sees and ends the connections of the whole team, and not only their own.
fn oversees(tx: &Tx) -> bool {
    tx.can("membership:manage")
}

/// The connections that work: of everyone for whoever manages the team, and otherwise one's own.
pub(crate) fn list(tx: &Tx) -> Result<Vec<Connection>> {
    let sql = format!(
        "SELECT {COLUMNS} WHERE c.tenant_id = ?1 AND c.ended_at IS NULL
           AND (?2 OR c.principal_id = ?3) ORDER BY c.created_at DESC, c.connection_id"
    );
    tx.all(&sql, (tx.tenant()?, oversees(tx), tx.principal_id()?), read)
}

/// One of them, also when it already ended.
fn one(tx: &Tx, id: &str) -> Result<Connection> {
    let sql = format!(
        "SELECT {COLUMNS} WHERE c.connection_id = ?1 AND c.tenant_id = ?2
           AND (?3 OR c.principal_id = ?4)"
    );
    let found = tx.one(&sql, (id, tx.tenant()?, oversees(tx), tx.principal_id()?), read)?;
    found.ok_or_else(|| Error::missing("NOT_FOUND", "Esa conexión no existe en este espacio."))
}

/// Fails when someone already has as many as they may.
fn room(tx: &Tx) -> Result<()> {
    let sql = "SELECT count(*) FROM connection
               WHERE tenant_id = ? AND principal_id = ? AND ended_at IS NULL";
    if tx.count(sql, (tx.tenant()?, tx.principal_id()?))? < LIMIT {
        return Ok(());
    }
    Err(Error::invalid(
        "CONNECTION_LIMIT",
        format!("Ya tienes {LIMIT} programas y claves. Desconecta los que no uses."),
    ))
}

/// Ends a connection. Its keys stop working right away.
pub(crate) fn end(tx: &Tx, id: &str) -> Result<Connection> {
    let connection = one(tx, id)?;
    if close(tx, id)? {
        tx.audit(
            session::event("program_disconnected", &connection.person)
                .meta("program", &connection.name),
        )?;
    }
    Ok(connection)
}

/// Ends everything that acts for someone who lost their access.
pub(crate) fn end_all(tx: &Tx, person: &str) -> Result<()> {
    let sql = "SELECT connection_id FROM connection WHERE principal_id = ? AND ended_at IS NULL";
    for id in tx.values::<String>(sql, [person])? {
        close(tx, &id)?;
    }
    Ok(())
}

/// Whether it was still working.
fn close(tx: &Tx, id: &str) -> Result<bool> {
    for table in ["connection_code", "connection_token"] {
        tx.run(&format!("DELETE FROM {table} WHERE connection_id = ?"), [id])?;
    }
    let sql = "UPDATE connection SET ended_at = ? WHERE connection_id = ? AND ended_at IS NULL";
    Ok(tx.run(sql, (tx.now(), id))? > 0)
}

/// Deletes what nobody can use any more.
pub(crate) fn sweep(tx: &Tx) -> Result<()> {
    let now = tx.now();
    // A program that never came for its keys was never connected.
    tx.run(
        "DELETE FROM connection WHERE used_at IS NULL AND connection_id IN (
            SELECT connection_id FROM connection_code WHERE used_at IS NULL AND expires_at <= ?)
         AND NOT EXISTS (SELECT 1 FROM connection_token t
                         WHERE t.connection_id = connection.connection_id)",
        [now],
    )?;
    for table in ["oauth_request", "connection_code", "connection_token"] {
        tx.run(&format!("DELETE FROM {table} WHERE expires_at <= ?"), [now])?;
    }
    // What has not been used for so long that no key of it is left.
    tx.run(
        "UPDATE connection SET ended_at = ?1 WHERE ended_at IS NULL
           AND NOT EXISTS (SELECT 1 FROM connection_token t WHERE t.connection_id = connection.connection_id)
           AND NOT EXISTS (SELECT 1 FROM connection_code k WHERE k.connection_id = connection.connection_id)",
        [now],
    )?;
    let old = now - TimeDelta::days(activity::DAYS);
    tx.run("DELETE FROM connection WHERE ended_at <= ?", [old])?;
    activity::sweep(tx, old)?;
    client::sweep(tx)
}
