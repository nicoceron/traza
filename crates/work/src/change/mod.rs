//! Changes that watches found, and what whoever answers for each one decided.

pub mod history;

use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::{Key, Tx};
use traza_kit::{At, Error, Result, Str, canonical, choice};

use crate::{
    change::history::Happened,
    compare::Difference,
    portfolio::Short,
    refresh::Observation,
    store::{self, READ, Receipt, WRITE},
    watch::Watch,
};

choice! {
    /// Whether somebody already looked at a change.
    pub enum State {
        Open = "open" => "Por revisar",
        Acknowledged = "acknowledged" => "Revisado",
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Change {
    pub change_id: String,
    pub watch_id: String,
    pub case_id: String,
    pub owner: String,
    pub version: i64,
    #[serde(flatten)]
    pub difference: Difference,
    pub before: Observation,
    pub after: Observation,
    pub state: State,
    /// What was decided, in the words of whoever decided it.
    #[serde(default)]
    pub receipt: Option<String>,
    #[serde(default)]
    pub acknowledged_by: Option<String>,
    #[serde(default)]
    pub acknowledged_at: Option<At>,
    pub created_at: At,
}

/// What somebody decides about a change.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Command {
    pub expected_version: i64,
    pub state: State,
    pub owner: Short,
    pub receipt: Str<1, 2000>,
}

traza_kit::unchecked!(Command);

pub fn get(tx: &Tx, id: &str) -> Result<Change> {
    let tenant = store::scope(tx, READ)?;
    let change: Change = tx
        .doc(
            "SELECT payload_json FROM repeat_change WHERE tenant_id = ? AND change_id = ?",
            (tenant, id),
        )?
        .ok_or_else(store::missing)?;
    traza_cases::folder::visible(tx, &change.case_id)?;
    Ok(change)
}

/// Saves what changed between two complete readings of a watch. The same change found again
/// opens only when somebody had already closed it.
pub fn detect(tx: &Tx, watch: &Watch, before: &Observation, after: &Observation) -> Result<()> {
    let difference = Difference::between(before, after);
    if !difference.matters() {
        return Ok(());
    }
    let digest = difference.digest(before, after);
    let known: Option<Change> = tx.doc(
        "SELECT payload_json FROM repeat_change
         WHERE tenant_id = ? AND watch_id = ? AND dedupe_sha256 = ?",
        (tx.tenant()?, &watch.watch_id, &digest),
    )?;
    match known {
        Some(change) if change.state == State::Open => Ok(()),
        Some(change) => recur(tx, change, before, after),
        None => {
            let change = Change {
                change_id: tx.id("change"),
                watch_id: watch.watch_id.clone(),
                case_id: watch.content.case_id.to_string(),
                owner: watch.content.owner.to_string(),
                version: 1,
                difference,
                before: before.clone(),
                after: after.clone(),
                state: State::Open,
                receipt: None,
                acknowledged_by: None,
                acknowledged_at: None,
                created_at: tx.now(),
            };
            first(tx, &change, &digest)
        }
    }
}

fn first(tx: &Tx, change: &Change, digest: &str) -> Result<()> {
    tx.run(
        "INSERT INTO repeat_change VALUES (?, ?, ?, ?, ?, ?)",
        (
            tx.tenant()?,
            &change.change_id,
            &change.watch_id,
            change.version,
            digest,
            canonical(change),
        ),
    )?;
    let event = store::event("watch_change_detected", &change.change_id)
        .meta("watch_id", &change.watch_id)
        .meta("case_id", &change.case_id);
    tx.audit(event)?;
    history::record(tx, change, Happened::Detected)
}

fn recur(tx: &Tx, mut change: Change, before: &Observation, after: &Observation) -> Result<()> {
    let previous = change.after.case_revision;
    change.version += 1;
    change.state = State::Open;
    change.before = before.clone();
    change.after = after.clone();
    change.receipt = None;
    change.acknowledged_by = None;
    change.acknowledged_at = None;
    replace(tx, &change)?;
    let event = store::event("change_recurred", &change.change_id)
        .meta("previous_after_revision", previous)
        .meta("after_revision", after.case_revision)
        .meta("version", change.version);
    tx.audit(event)?;
    history::record(tx, &change, Happened::Recurred)
}

fn replace(tx: &Tx, change: &Change) -> Result<()> {
    tx.run_one(
        "UPDATE repeat_change SET version = ?, payload_json = ?
         WHERE tenant_id = ? AND change_id = ?",
        (change.version, canonical(change), tx.tenant()?, &change.change_id),
        store::missing,
    )
}

/// Closes a change or opens it again, with who answers for it from now on and why.
pub fn command(tx: &Tx, id: &str, body: &Command, key: &Key) -> Result<Change> {
    store::scope(tx, WRITE)?;
    let mut change = get(tx, id)?;
    let asked = json!({
        "id": id,
        "expected_version": body.expected_version,
        "state": body.state,
        "owner": body.owner,
        "receipt": body.receipt,
    });
    let receipt = Receipt::new(key, "change.command", &asked);
    if let Some(done) = receipt.answer(tx)? {
        return Ok(done);
    }
    store::same_version(change.version, body.expected_version)?;
    store::answers(tx, &body.owner)?;
    let closed = body.state == State::Acknowledged;
    change.state = body.state;
    change.owner = body.owner.to_string();
    change.receipt = Some(body.receipt.to_string());
    change.acknowledged_by = if closed { Some(tx.principal_id()?.to_owned()) } else { None };
    change.acknowledged_at = closed.then(|| tx.now());
    change.version += 1;
    replace(tx, &change)?;
    let event = store::event(&format!("change_{}", body.state.as_str()), id)
        .meta("owner", &body.owner)
        .meta("receipt", &body.receipt)
        .meta("version", change.version);
    tx.audit(event)?;
    history::record(tx, &change, Happened::Reviewed)?;
    receipt.keep(tx, &change)?;
    Ok(change)
}

/// A version of a change that nobody kept.
pub(crate) fn not_kept() -> Error {
    Error::missing("CHANGE_REVISION_NOT_FOUND", "No guardamos esa versión del cambio.")
}
