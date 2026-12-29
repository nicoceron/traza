//! What programs did in a workspace, for whoever connected them and whoever manages it.

use std::collections::HashMap;

use traza_db::{Actor, Tx};
use traza_kit::{At, Month, Page, Result, cursor_decode};
use traza_web::{App, Viewer};

use super::oversees;

/// Days that it stays.
pub(crate) const DAYS: i64 = 90;
/// Seconds between two notes of when a connection was last used.
const NOTE: i64 = 60;

/// Says in a few words what a program did, by the name of the operation or of the tool that it
/// used. The part of Traza that answers programs registers it.
pub struct Deeds(pub fn(&str) -> Option<String>);

/// One request of a program.
#[derive(Debug, Clone)]
pub(crate) struct Use {
    id: i64,
    pub at: At,
    /// The person that it acted for, or the key of the workspace that it used.
    pub person: String,
    pub program: String,
    pub action: String,
    pub status: u16,
}

/// Which of them to show.
#[derive(Debug, Default)]
pub(crate) struct Filter<'a> {
    pub connection: Option<&'a str>,
    /// A key of the workspace.
    pub key: Option<&'a str>,
    pub failed: bool,
}

/// Notes what a program did. Nobody waits for it.
pub(crate) fn hears(app: &App, viewer: &Viewer, did: &str, status: u16) {
    let Some(tenant) = viewer.tenant.clone() else { return };
    let (db, person, did) = (app.db.clone(), viewer.principal.clone(), did.to_owned());
    let through = viewer.through.as_ref();
    let program = through.map_or(&viewer.name, |through| &through.program).clone();
    let connection = through.and_then(|through| through.connection.clone());
    tokio::task::spawn_blocking(move || {
        let noted = db.write(&Actor::system("programs").within(&tenant), |tx| {
            let now = tx.now();
            tx.run(
                "INSERT INTO program_use VALUES (NULL, ?, ?, ?, ?, ?, ?, ?)",
                (&tenant, &person, &connection, &program, &did, status, now),
            )?;
            let earlier = now - chrono::TimeDelta::seconds(NOTE);
            tx.run(
                "UPDATE connection SET used_at = ?1
                 WHERE connection_id = ?2 AND (used_at IS NULL OR used_at < ?3)",
                (now, &connection, earlier),
            )?;
            Ok(())
        });
        if let Err(error) = noted {
            tracing::warn!(%error, "what a program did was not noted");
        }
    });
}

/// The last requests, of everybody for whoever manages the team and otherwise one's own.
pub(crate) fn recent(
    tx: &Tx,
    filter: &Filter<'_>,
    cursor: Option<&str>,
    limit: usize,
) -> Result<Page<Use>> {
    const SCOPE: &str = "program_use";
    let position = cursor_decode(cursor, SCOPE)?;
    let before = position.and_then(|values| values.first()?.parse::<i64>().ok());
    let rows = tx.all(
        "SELECT use_id, at, principal_id, program, action, status FROM program_use
         WHERE tenant_id = ?1 AND (?2 OR principal_id = ?3) AND use_id < ?4
           AND (?5 IS NULL OR connection_id = ?5) AND (?6 IS NULL OR principal_id = ?6)
           AND (NOT ?7 OR status >= 400) ORDER BY use_id DESC LIMIT ?8",
        (
            tx.tenant()?,
            oversees(tx),
            tx.principal_id()?,
            before.unwrap_or(i64::MAX),
            filter.connection,
            filter.key,
            filter.failed,
            limit as i64 + 1,
        ),
        |row| {
            Ok(Use {
                id: row.get(0)?,
                at: row.get(1)?,
                person: row.get(2)?,
                program: row.get(3)?,
                action: row.get(4)?,
                status: row.get(5)?,
            })
        },
    )?;
    Ok(Page::from_rows(rows, limit, SCOPE, |one| vec![one.id.to_string()]))
}

/// What each key of the workspace asked this month, and when it last did.
pub(crate) fn used(tx: &Tx) -> Result<HashMap<String, (i64, At)>> {
    let month = Month::of(tx.now()).starts();
    let rows = tx.all(
        "SELECT principal_id, sum(at >= ?2), max(at) FROM program_use
         WHERE tenant_id = ?1 AND connection_id IS NULL GROUP BY principal_id",
        (tx.tenant()?, month),
        |row| Ok((row.get(0)?, (row.get(1)?, row.get(2)?))),
    )?;
    Ok(rows.into_iter().collect())
}

pub(super) fn sweep(tx: &Tx, before: At) -> Result<()> {
    tx.run("DELETE FROM program_use WHERE at <= ?", [before])?;
    Ok(())
}
