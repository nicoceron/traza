//! What people decided about each source. Every decision names the one before it.

use serde::{Deserialize, Serialize};
use traza_db::{Event, Key, Tx, sealed};
use traza_kit::{At, Digest, Error, Page, Result, Str, choice, unchecked};

use crate::{
    capability::State,
    catalog,
    incident::{self, Proof},
    meaning,
    record::{self, Sealed},
};

const RECEIPTS: &str = "source_operation_receipt";

choice! {
    pub enum Action {
        Quarantine = "quarantine" => "Poner en pausa",
        Withdraw = "withdraw" => "Retirar",
        Restore = "restore" => "Volver a abrir",
    }
}

impl Action {
    /// Where a source must stand before the action and where it ends.
    const fn change(self) -> (&'static [State], State) {
        match self {
            Self::Quarantine => (&[State::Active], State::Quarantined),
            Self::Withdraw => (&[State::Active, State::Quarantined], State::Withdrawn),
            Self::Restore => (&[State::Quarantined, State::Withdrawn], State::Active),
        }
    }

    pub fn allowed(self, from: State) -> bool {
        self.change().0.contains(&from)
    }
}

choice! {
    /// What is looked at before a source is trusted.
    pub enum Aspect {
        Schema = "schema" => "Formato",
        Meaning = "semantic" => "Significado",
        Freshness = "freshness" => "Fecha de los datos",
        Budget = "budget" => "Límites de lectura",
    }
}

choice! {
    pub enum Verdict {
        Passed = "passed" => "Bien",
        Attention = "attention" => "Por revisar",
        Failed = "failed" => "Con problemas",
        Unknown = "not_evaluated" => "Sin comprobar",
    }
}

/// One aspect of a source and how it was found.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Gate {
    pub gate: Aspect,
    pub state: Verdict,
    pub code: String,
    pub detail: String,
}

impl Gate {
    pub fn new(gate: Aspect, state: Verdict, code: &str, detail: impl Into<String>) -> Self {
        Self { gate, state, code: code.into(), detail: detail.into() }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Decision {
    pub schema_version: String,
    pub capability_id: String,
    pub revision: i64,
    pub action: Action,
    pub state: State,
    pub reason: String,
    /// What people read while the source is closed.
    pub customer_message: String,
    pub gate_snapshot: Vec<Gate>,
    pub index_sha256: Option<String>,
    pub decided_by: String,
    pub decided_by_tenant: String,
    pub decided_at: At,
    pub previous_sha256: Option<String>,
    pub sha256: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Decide {
    /// The open changes of format the person was looking at when they decided to reopen.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub incident_snapshot_sha256: Option<Digest>,
    #[serde(default)]
    pub expected_revision: Option<i64>,
    pub action: Action,
    pub reason: Str<10, 2000>,
    pub customer_message: Str<10, 300>,
}
unchecked!(Decide);

impl Decide {
    /// Digest that ties the command to its key.
    pub fn request(&self, id: &str) -> String {
        traza_kit::digest(&serde_json::json!({"action": "capability", "subject": id, "body": self}))
    }
}

/// How the source looked when the person decided.
#[derive(Debug, Clone, Default)]
pub struct Findings {
    pub gates: Vec<Gate>,
    pub index_sha256: Option<String>,
    /// Fresh evidence that the open changes of format are over.
    pub proof: Option<Proof>,
}

fn damaged() -> Error {
    Error::integrity(
        "CAPABILITY_DECISION_INVALID",
        "Una decisión guardada sobre esta fuente cambió después de guardarse.",
    )
}

pub(crate) fn differs() -> Error {
    Error::conflict("SOURCE_OPERATION_MISMATCH", "Esa clave ya se usó para otra decisión.")
}

const ROW: &str = "SELECT d.payload_json, d.sha256, json_object(
        'capability_id', d.capability_id, 'revision', d.revision, 'action', d.action,
        'state', d.state, 'decided_by', d.actor_id, 'decided_by_tenant', d.actor_tenant_id,
        'previous_sha256', (SELECT p.sha256 FROM source_capability_decision p
            WHERE p.capability_id = d.capability_id AND p.revision = d.revision - 1))
    FROM source_capability_decision d WHERE d.capability_id = ?1";

/// The newest decision about a source, or one exact earlier one.
pub(crate) fn latest(tx: &Tx, id: &str, revision: Option<i64>) -> Result<Option<Decision>> {
    let row = tx.one(
        &format!("{ROW} AND (?2 IS NULL OR d.revision = ?2) ORDER BY d.revision DESC LIMIT 1"),
        (id, revision),
        Sealed::from_row,
    )?;
    row.map(|row| row.open().ok_or_else(damaged)).transpose()
}

/// Decisions about a source, newest first.
pub fn history(tx: &Tx, id: &str, before: Option<i64>, limit: usize) -> Result<Page<Decision>> {
    tx.require("source:operate")?;
    let rows = tx.all(
        &format!("{ROW} AND (?2 IS NULL OR d.revision < ?2) ORDER BY d.revision DESC LIMIT ?3"),
        (id, before, limit as i64 + 1),
        Sealed::from_row,
    )?;
    let mut items: Vec<Decision> =
        rows.iter().map(|row| row.open().ok_or_else(damaged)).collect::<Result<_>>()?;
    let more = items.len() > limit;
    items.truncate(limit);
    let next_cursor = items.last().filter(|_| more).map(|last| last.revision.to_string());
    Ok(Page { items, next_cursor })
}

/// The decision a command with this key already produced.
pub fn replay(tx: &Tx, key: &str, request: &str) -> Result<Option<Decision>> {
    match record::receipt(tx, RECEIPTS, key, request, differs)? {
        Some((_, id, revision)) => latest(tx, &id, Some(revision)),
        None => Ok(None),
    }
}

/// Pauses, withdraws or reopens a source for everyone, from the next read on.
pub fn decide(tx: &Tx, id: &str, body: &Decide, found: &Findings, key: &Key) -> Result<Decision> {
    tx.require("source:operate")?;
    let request = body.request(id);
    if let Some(done) = replay(tx, key.as_str(), &request)? {
        return Ok(done);
    }
    let current = latest(tx, id, None)?;
    if body.expected_revision != current.as_ref().map(|decision| decision.revision) {
        return Err(Error::conflict(
            "CAPABILITY_VERSION_CONFLICT",
            "Alguien cambió el estado de esta fuente. Ábrela de nuevo antes de decidir.",
        ));
    }
    let open = incident::active(tx, id)?;
    let stands = match current.as_ref().map_or(State::Active, |decision| decision.state) {
        State::Active if !open.is_empty() => State::Quarantined,
        state => state,
    };
    if !body.action.allowed(stands) {
        return Err(Error::conflict(
            "CAPABILITY_TRANSITION_INVALID",
            "La fuente ya está en ese estado o no puede pasar a él.",
        ));
    }
    if body.action == Action::Restore {
        reopen(tx, id, body, found, &open)?;
    }
    let decision = save(tx, id, body, found, current.as_ref())?;
    if let Some(proof) = found.proof.as_ref().filter(|_| body.action == Action::Restore) {
        incident::resolve(tx, &decision, proof)?;
    }
    record::remember(tx, RECEIPTS, key, &request, ("capability", id, decision.revision))?;
    tx.audit(
        Event::new(
            &format!("source_capability.{}", body.action),
            "source:operate",
            "source_capability",
            id,
        )
        .reason("platform_source_operation")
        .meta("revision", decision.revision)
        .meta("state", decision.state)
        .meta("sha256", &decision.sha256),
    )?;
    Ok(decision)
}

/// Reopening needs more than a wish: nothing about the source may be failing now.
fn reopen(
    tx: &Tx,
    id: &str,
    body: &Decide,
    found: &Findings,
    open: &[incident::Active],
) -> Result<()> {
    let seen = body.incident_snapshot_sha256.as_ref().map(Digest::as_str);
    if !open.is_empty() && seen != Some(incident::snapshot(open).as_str()) {
        return Err(incident::changed());
    }
    incident::check_proof(open, found.proof.as_ref(), tx.now())?;
    if !meaning::blocking(&meaning::current(tx)?, id).is_empty() {
        return Err(Error::invalid(
            "CAPABILITY_MEANING_REJECTED",
            "El significado de uno de sus datos está rechazado. Apruébalo antes de volver a abrir.",
        ));
    }
    let installed =
        found.gates.iter().any(|gate| gate.gate == Aspect::Schema && gate.state == Verdict::Passed);
    if found.index_sha256.is_none() || (catalog::layer_of(id).is_some() && !installed) {
        return Err(incident::no_evidence());
    }
    let failing = |gate: &&Gate| {
        gate.state == Verdict::Failed && matches!(gate.gate, Aspect::Schema | Aspect::Meaning)
    };
    match found.gates.iter().find(failing) {
        Some(gate) => Err(Error::invalid("CAPABILITY_GATE_FAILED", gate.detail.clone())),
        None => Ok(()),
    }
}

fn save(
    tx: &Tx,
    id: &str,
    body: &Decide,
    found: &Findings,
    current: Option<&Decision>,
) -> Result<Decision> {
    let mut decision = Decision {
        schema_version: "capability-decision/1".into(),
        capability_id: id.into(),
        revision: current.map_or(1, |decision| decision.revision + 1),
        action: body.action,
        state: body.action.change().1,
        reason: body.reason.to_string(),
        customer_message: body.customer_message.to_string(),
        gate_snapshot: found.gates.clone(),
        index_sha256: found.index_sha256.clone(),
        decided_by: tx.principal_id()?.into(),
        decided_by_tenant: tx.tenant()?.into(),
        decided_at: tx.now(),
        previous_sha256: current.map(|decision| decision.sha256.clone()),
        sha256: String::new(),
    };
    let (payload, sha256) = sealed(&decision, "sha256")?;
    decision.sha256 = sha256;
    tx.run(
        "INSERT INTO source_capability_decision VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            id,
            decision.revision,
            decision.action,
            decision.state,
            &decision.decided_by,
            &decision.decided_by_tenant,
            decision.decided_at,
            &decision.sha256,
            payload,
        ),
    )?;
    Ok(decision)
}
