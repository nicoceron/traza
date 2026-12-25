//! What portfolios, batches, watches and changes share: who may open them, who answers for them,
//! receipts of commands and their history.

use std::collections::HashSet;

use serde::{Serialize, de::DeserializeOwned};
use serde_json::json;
use traza_cases::folder::{self, VISIBLE};
use traza_db::{Event, Key, Tx};
use traza_kit::{Error, Kind, Result, canonical, digest};

pub const READ: &str = "case:read";
pub const WRITE: &str = "case:write";

/// The workspace, for someone who may do this in it.
pub fn scope<'a>(tx: &'a Tx, permission: &str) -> Result<&'a str> {
    tx.require(permission)?;
    tx.tenant()
}

pub fn missing() -> Error {
    Error::missing("REPEAT_NOT_FOUND", "Eso no existe o no tienes acceso.")
}

pub fn same_version(current: i64, expected: i64) -> Result<()> {
    if current == expected {
        return Ok(());
    }
    Err(Error::conflict(
        "REPEAT_VERSION_CONFLICT",
        "Esto cambió mientras lo tenías abierto. Ábrelo de nuevo y repite tu cambio.",
    )
    .with("current", current)
    .with("expected", expected))
}

/// Refuses someone who cannot act in the workspace today.
pub fn answers(tx: &Tx, person: &str) -> Result<()> {
    match tx.member(person) {
        Ok(_) => Ok(()),
        Err(error) if error.is("ASSIGNMENT_MEMBER_UNAVAILABLE") => Err(Error::invalid(
            "REPEAT_OWNER_INVALID",
            "El responsable tiene que ser alguien del equipo con acceso.",
        )),
        Err(error) => Err(error),
    }
}

/// The cases among these that the person may not open.
pub fn closed(tx: &Tx, cases: &[&str]) -> Result<HashSet<String>> {
    let closed: Vec<String> = tx.values(
        &format!(
            "SELECT value FROM json_each(?2) WHERE value NOT IN (
                SELECT c.case_id FROM cases_case c WHERE c.tenant_id = ?1
                  AND c.case_id IN (SELECT value FROM json_each(?2)) AND {VISIBLE})"
        ),
        (tx.tenant()?, canonical(&cases)),
    )?;
    Ok(closed.into_iter().collect())
}

/// Fails like a case that cannot be opened when any of these is one.
pub fn open(tx: &Tx, cases: &[&str]) -> Result<()> {
    match closed(tx, cases)?.iter().next() {
        Some(case) => folder::visible(tx, case).map(|_| ()),
        None => Ok(()),
    }
}

/// Whether an error says that a case does not exist for this person.
pub fn unavailable(error: &Error) -> bool {
    matches!(error.kind(), Kind::NotFound | Kind::Forbidden)
}

/// Condition that leaves out the records that name a case the person may not open. `cases` is
/// the list in the stored document and `field` the name of the case in each element.
pub fn whole(record: &str, cases: &str) -> String {
    format!(
        "NOT EXISTS (SELECT 1 FROM json_each({record}.payload_json, '$.{cases}') named
            WHERE NOT EXISTS (SELECT 1 FROM cases_case c WHERE c.tenant_id = {record}.tenant_id
                AND c.case_id = named.value ->> '$.case_id' AND {VISIBLE}))"
    )
}

/// An event in the history of a portfolio, a batch, a watch or a change.
pub fn event(name: &str, id: &str) -> Event {
    Event::new(name, WRITE, "case_collection", id).reason("private_repeated_work")
}

/// The first part of a list by identifier, and where the next one starts.
pub fn page<T>(
    mut rows: Vec<T>,
    limit: usize,
    id: impl Fn(&T) -> &str,
) -> (Vec<T>, Option<String>) {
    let more = rows.len() > limit;
    rows.truncate(limit);
    let next = rows.last().filter(|_| more).map(|last| id(last).to_owned());
    (rows, next)
}

/// A command as its receipt knows it: the key it came with and what it asked for.
#[derive(Debug, Clone)]
pub struct Receipt {
    key: String,
    request: String,
}

impl Receipt {
    pub fn new(key: &Key, action: &str, body: &impl Serialize) -> Self {
        let request = digest(&json!({"action": action, "body": body}));
        Self { key: digest(&key.as_str()), request }
    }

    /// What the same command was answered before.
    pub fn answer<T: DeserializeOwned>(&self, tx: &Tx) -> Result<Option<T>> {
        let Some((person, request, payload)) = find(tx, &self.key)? else { return Ok(None) };
        if person != tx.principal_id()? || request != self.request {
            return Err(Error::conflict(
                "REPEAT_IDEMPOTENCY_CONFLICT",
                "Esa clave ya se usó para otra solicitud.",
            ));
        }
        Ok(Some(serde_json::from_str(&payload)?))
    }

    /// Keeps the answer. A command that is still running replaces it as it goes on.
    pub fn keep(&self, tx: &Tx, answer: &impl Serialize) -> Result<()> {
        tx.run(
            "INSERT INTO repeat_operation VALUES (?1, ?2, ?3, ?4, ?5)
             ON CONFLICT (tenant_id, key_hash) DO UPDATE SET payload_json = excluded.payload_json",
            (tx.tenant()?, &self.key, tx.principal_id()?, &self.request, canonical(answer)),
        )?;
        Ok(())
    }
}

type Kept = (String, String, String);

fn find(tx: &Tx, key: &str) -> Result<Option<Kept>> {
    tx.one(
        "SELECT principal_id, request_hash, payload_json FROM repeat_operation
         WHERE tenant_id = ? AND key_hash = ?",
        (tx.tenant()?, key),
        |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
    )
}

/// The answer kept for a key, for whoever sent the command and knows what it asked.
pub fn receipt(tx: &Tx, key: &str, request: &str) -> Result<serde_json::Value> {
    scope(tx, READ)?;
    let Some((person, kept, payload)) = find(tx, &digest(&key))? else {
        return Err(Error::missing(
            "REPEAT_OPERATION_NOT_FOUND",
            "Todavía no hay una respuesta guardada para esa solicitud.",
        ));
    };
    if person != tx.principal_id()? || kept != request {
        return Err(Error::conflict(
            "REPEAT_OPERATION_MISMATCH",
            "Esa clave es de otra solicitud.",
        ));
    }
    Ok(serde_json::from_str(&payload)?)
}
