//! Hiding a case completely, by whoever runs this installation.
//!
//! A quarantined case does not exist for anyone in the workspace, not even for the person who
//! created it. Its content never changes, so bringing it back shows it exactly as it was.

use serde::{Deserialize, Serialize};
use traza_db::{Event, Row, Tx, rusqlite};
use traza_kit::{At, Error, Result, choice};

choice! {
    pub enum Action {
        Quarantine = "quarantine" => "Lo ocultó",
        Restore = "restore" => "Volvió a mostrarlo",
    }
}

/// One entry of the ledger. Nobody can edit or remove it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct QuarantineEvent {
    pub event_id: String,
    pub tenant_id: String,
    pub case_id: String,
    pub action: Action,
    pub case_version: i64,
    pub reason_code: String,
    pub principal_id: String,
    pub created_at: At,
    pub prior_event_id: Option<String>,
    pub audit_event_id: String,
}

/// What the operator orders and the state they were looking at.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SetQuarantine {
    pub action: Action,
    pub expected_version: i64,
    /// The latest entry of the ledger, or `None` when the case was never hidden.
    pub expected_event_id: Option<String>,
    /// Uppercase code, such as `SYNTHETIC_CONTENT`.
    pub reason_code: String,
}

/// Whether this person runs the installation for this workspace.
pub fn operator(tx: &Tx) -> Result<bool> {
    let person = tx.principal()?;
    Ok(person.roles.iter().any(|role| role == "platform_admin")
        && person.tenant_id.as_deref() == Some(tx.tenant()?)
        && person.can("case:quarantine"))
}

/// Every entry about a case, newest first.
pub fn ledger(tx: &Tx, case: &str) -> Result<Vec<QuarantineEvent>> {
    allowed(tx)?;
    tx.all(
        "SELECT event_id, tenant_id, case_id, action, case_version, reason_code, principal_id,
            created_at, prior_event_id, audit_event_id
         FROM cases_quarantine_event WHERE tenant_id = ? AND case_id = ?
         ORDER BY sequence DESC LIMIT 100",
        (tx.tenant()?, case),
        entry,
    )
}

/// Hides a case or brings it back, once per state of its ledger.
pub fn set(tx: &Tx, case: &str, change: &SetQuarantine) -> Result<QuarantineEvent> {
    allowed(tx)?;
    let tenant = tx.tenant()?;
    if change.expected_version < 0 {
        return Err(Error::invalid(
            "EXPECTED_VERSION_REQUIRED",
            "Indica la versión del caso que estás viendo.",
        ));
    }
    if !reason_code(&change.reason_code) {
        return Err(Error::invalid(
            "QUARANTINE_REASON_INVALID",
            "El motivo es un código en mayúsculas, sin espacios.",
        ));
    }
    let version = tx
        .value(
            "SELECT version FROM cases_case WHERE tenant_id = ? AND case_id = ?",
            (tenant, case),
        )?
        .ok_or_else(|| Error::missing("CASE_NOT_FOUND", "Ese caso no existe en este espacio."))?;
    crate::same_version(version, change.expected_version)?;
    let prior = ledger(tx, case)?.into_iter().next();
    if prior.as_ref().map(|event| &event.event_id) != change.expected_event_id.as_ref() {
        return Err(Error::conflict(
            "QUARANTINE_EVENT_CONFLICT",
            "Alguien ocultó o mostró este caso mientras lo veías. Mira cómo quedó.",
        ));
    }
    let hidden = prior.as_ref().is_some_and(|event| event.action == Action::Quarantine);
    if hidden != (change.action == Action::Restore) {
        return Err(Error::conflict(
            "QUARANTINE_STATE_CONFLICT",
            if hidden { "El caso ya está oculto." } else { "El caso no está oculto." },
        ));
    }
    append(tx, case, version, prior.map(|event| event.event_id), change)
}

/// The audit entry goes first, because the ledger refuses an entry without one.
fn append(
    tx: &Tx,
    case: &str,
    version: i64,
    prior: Option<String>,
    change: &SetQuarantine,
) -> Result<QuarantineEvent> {
    let event_id = tx.id("quarantine");
    let hide = change.action == Action::Quarantine;
    let audit_event_id = tx.audit(
        Event::new("case_quarantine", &format!("case:{}", change.action), "case", case)
            .applied()
            .reason(&change.reason_code)
            .meta("quarantine_event_id", &event_id)
            .meta("prior_event_id", &prior)
            .meta("case_version", version)
            .meta("before_quarantined", !hide)
            .meta("after_quarantined", hide),
    )?;
    let event = QuarantineEvent {
        event_id,
        tenant_id: tx.tenant()?.into(),
        case_id: case.into(),
        action: change.action,
        case_version: version,
        reason_code: change.reason_code.clone(),
        principal_id: tx.principal_id()?.into(),
        created_at: tx.now(),
        prior_event_id: prior,
        audit_event_id,
    };
    tx.run(
        "INSERT INTO cases_quarantine_event (event_id, tenant_id, case_id, action, case_version,
            reason_code, principal_id, created_at, prior_event_id, audit_event_id)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            &event.event_id,
            &event.tenant_id,
            case,
            event.action,
            version,
            &event.reason_code,
            &event.principal_id,
            event.created_at,
            &event.prior_event_id,
            &event.audit_event_id,
        ),
    )?;
    Ok(event)
}

fn allowed(tx: &Tx) -> Result<()> {
    if operator(tx)? {
        return Ok(());
    }
    Err(Error::forbidden(
        "PERMISSION_DENIED",
        "Solo quien administra esta instalación puede ocultar un caso.",
    ))
}

fn reason_code(code: &str) -> bool {
    code.len() <= 100
        && code.starts_with(|c: char| c.is_ascii_uppercase())
        && code.bytes().all(|b| b.is_ascii_uppercase() || b.is_ascii_digit() || b == b'_')
}

fn entry(row: &Row<'_>) -> rusqlite::Result<QuarantineEvent> {
    Ok(QuarantineEvent {
        event_id: row.get(0)?,
        tenant_id: row.get(1)?,
        case_id: row.get(2)?,
        action: row.get(3)?,
        case_version: row.get(4)?,
        reason_code: row.get(5)?,
        principal_id: row.get(6)?,
        created_at: row.get(7)?,
        prior_event_id: row.get(8)?,
        audit_event_id: row.get(9)?,
    })
}
