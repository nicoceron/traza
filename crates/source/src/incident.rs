//! Changes of format and damaged files that Traza noticed. They close a source until a person
//! reopens it.

use std::collections::BTreeSet;

use chrono::TimeDelta;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_db::{Actor, Event, Tx, sealed};
use traza_kit::{At, Error, Result, canonical, digest, sha256};

use crate::{
    capability::{BUYERS, DIRECTORY},
    catalog,
    decision::{self, Action, Decision},
    record::Sealed,
};

/// Open changes one source may have at once.
const OPEN: usize = 20;
/// Closed changes that are checked again on every read.
const CLOSED: usize = 1000;
/// How long an observation or a proof counts as current.
const CURRENT: TimeDelta = TimeDelta::minutes(5);

/// What a reader saw that does not match what it expects.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Failure {
    pub capability_id: String,
    /// Where it was seen, such as `www.datos.gov.co:6cat-2gcs`.
    pub source_id: String,
    pub producer_version: String,
    pub expected_schema_sha256: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub revision_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub manifest_sha256: Option<String>,
    pub category: String,
    pub code: String,
    /// Names this one observation, so saving it twice changes nothing.
    pub observation_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub observed_schema_sha256: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub response_sha256: Option<String>,
    pub observed_at: At,
    /// The damaged file, when the failure is about something that this installation stores.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub evidence: Option<Value>,
}

impl Failure {
    /// Whether a stored file is damaged. Otherwise a source changed its format.
    pub fn is_damage(&self) -> bool {
        self.evidence.is_some()
    }

    /// Names the failure itself, whenever it is seen.
    pub fn fingerprint(&self) -> String {
        let mut value = json!(self);
        if let Some(fields) = value.as_object_mut() {
            for field in ["observation_id", "response_sha256", "observed_at"] {
                fields.remove(field);
            }
        }
        digest(&value)
    }

    fn binding(&self) -> [&str; 4] {
        [&self.capability_id, &self.source_id, &self.producer_version, &self.expected_schema_sha256]
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Incident {
    pub incident_id: String,
    pub first_observation: Failure,
    pub recorded_at: At,
    pub sha256: String,
}

/// A change that nobody has closed yet.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Active {
    pub incident: Incident,
    pub latest_observation: Failure,
}

/// Digest of the changes that are open now. Who reopens a source says which ones they saw.
pub fn snapshot(open: &[Active]) -> String {
    digest(&open)
}

/// Fresh evidence that a source answers as its readers expect.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SourceProof {
    pub capability_id: String,
    pub source_id: String,
    pub producer_version: String,
    pub expected_schema_sha256: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub revision_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub manifest_sha256: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub response_sha256: Option<String>,
    pub observed_at: At,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub verified: Option<Value>,
}

impl SourceProof {
    fn binding(&self) -> [&str; 4] {
        [&self.capability_id, &self.source_id, &self.producer_version, &self.expected_schema_sha256]
    }

    /// Whether it shows that a failure is over. Either the columns are right again, or the file
    /// that failed is whole, or another one that is whole replaced it.
    pub(crate) fn repairs(&self, failure: &Failure) -> bool {
        let Some(damage) = &failure.evidence else { return self.response_sha256.is_some() };
        let Some(verified) = &self.verified else { return false };
        let used = verified["revision_id"].as_str();
        let other = used.is_some() && used != failure.revision_id.as_deref();
        // The same edition can also be downloaded again, and its file is then a new one.
        let stored_at = At::deserialize(&verified["stored_at"]).ok();
        if other || stored_at.is_some_and(|at| at > failure.observed_at) {
            return true;
        }
        self.manifest_sha256 == failure.manifest_sha256
            && verified["files"].as_array().into_iter().flatten().any(|file| {
                file["artifact"] == damage["artifact"]
                    && file["sha256"] == damage["expected_sha256"]
                    && file["bytes"] == damage["bytes"]
            })
    }

    /// Adds what another check of the same source showed.
    pub(crate) fn and(self, other: Self) -> Self {
        Self {
            revision_id: self.revision_id.or(other.revision_id),
            manifest_sha256: self.manifest_sha256.or(other.manifest_sha256),
            response_sha256: self.response_sha256.or(other.response_sha256),
            verified: self.verified.or(other.verified),
            ..self
        }
    }
}

/// Evidence for every open change of one source, taken together.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Proof {
    pub incident_ids: Vec<String>,
    pub snapshot_sha256: String,
    pub started_at: At,
    pub completed_at: At,
    pub sources: Vec<SourceProof>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub geo_current: Option<Value>,
}

/// Sources that the installation may close on its own.
fn monitored(id: &str) -> bool {
    matches!(id, BUYERS | DIRECTORY) || catalog::layer_of(id).is_some()
}

/// What people read while a detected change is open.
pub(crate) fn message(seen: &Failure) -> String {
    let subject = match seen.capability_id.as_str() {
        BUYERS => "Las compras públicas están",
        DIRECTORY => "El directorio de empresas está",
        _ => "La capa está",
    };
    let cause = if seen.is_damage() {
        "uno de sus archivos no coincide con su registro"
    } else {
        "la fuente cambió su formato"
    };
    format!("{subject} en revisión porque {cause}.")
}

fn damaged() -> Error {
    Error::integrity(
        "SOURCE_INCIDENT_INVALID",
        "El registro de un cambio de formato no coincide con su sello.",
    )
}

fn unresolved() -> Error {
    Error::integrity(
        "SOURCE_RESOLUTION_INVALID",
        "El registro del cierre de un cambio de formato no coincide con su sello.",
    )
}

fn too_many() -> Error {
    Error::integrity("SOURCE_INCIDENT_BOUND", "Hay demasiados cambios de formato sin cerrar.")
}

pub(crate) fn changed() -> Error {
    Error::conflict(
        "CAPABILITY_INCIDENT_CHANGED",
        "Se detectó otro cambio de formato mientras decidías. Revísalo antes de volver a abrir.",
    )
}

pub(crate) fn no_evidence() -> Error {
    Error::invalid(
        "CAPABILITY_RESTORE_EVIDENCE_REQUIRED",
        "Falta comprobar que la fuente responde como se espera. Compruébala y vuelve a intentarlo.",
    )
}

const ROW: &str = "SELECT i.payload_json, i.sha256, json_object('incident_id', i.incident_id),
        i.fingerprint, i.capability_id
    FROM source_incident i";

type Stored = (Sealed, String, String);

fn stored(row: &traza_db::Row) -> traza_db::rusqlite::Result<Stored> {
    Ok((Sealed::from_row(row)?, row.get(3)?, row.get(4)?))
}

fn open_incident(tx: &Tx, (sealed, fingerprint, capability): &Stored) -> Result<Active> {
    let incident: Incident = sealed.open().ok_or_else(damaged)?;
    let first = &incident.first_observation;
    if first.fingerprint() != *fingerprint || first.capability_id != *capability {
        return Err(damaged());
    }
    let latest = tx.one(
        "SELECT payload_json, sha256, observation_id FROM source_schema_observation
         WHERE incident_id = ? ORDER BY sequence DESC LIMIT 1",
        [&incident.incident_id],
        |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
    )?;
    let latest = match latest {
        Some(latest) => observation(latest),
        // Reading a damaged file again adds nothing, so there is only what was seen first.
        None => first.is_damage().then(|| first.clone()),
    };
    let same = |latest: &Failure| latest.fingerprint() == *fingerprint;
    let latest_observation = latest.filter(same).ok_or_else(damaged)?;
    Ok(Active { incident, latest_observation })
}

fn observation((text, sha, id): (String, String, String)) -> Option<Failure> {
    let seen: Failure = serde_json::from_str(&text).ok()?;
    (sha256(&text) == sha && seen.observation_id == id).then_some(seen)
}

/// Changes of a source that a person has not closed.
pub fn active(tx: &Tx, id: &str) -> Result<Vec<Active>> {
    if !monitored(id) {
        return Ok(Vec::new());
    }
    let closed = closed(tx, id)?;
    let rows = tx.all(
        &format!("{ROW} WHERE i.capability_id = ? ORDER BY i.incident_id LIMIT ?"),
        (id, (OPEN + CLOSED + 1) as i64),
        stored,
    )?;
    if rows.len() > OPEN + CLOSED {
        return Err(too_many());
    }
    let mut open = Vec::new();
    for row in &rows {
        let item = open_incident(tx, row)?;
        if !closed.contains(&item.incident.incident_id) {
            open.push(item);
        }
    }
    if open.len() > OPEN { Err(too_many()) } else { Ok(open) }
}

/// Stored versions whose damaged file closed a source, until a person opens it again.
pub(crate) fn damaged_versions(tx: &Tx, id: &str) -> Result<BTreeSet<String>> {
    let open = active(tx, id)?.into_iter().map(|item| item.incident.first_observation);
    Ok(open.filter(Failure::is_damage).filter_map(|seen| seen.revision_id).collect())
}

/// Every change that was found in a source, closed ones too, newest first.
pub fn history(tx: &Tx, id: &str, limit: usize) -> Result<Vec<Incident>> {
    let rows = tx.all(
        &format!(
            "{ROW} WHERE i.capability_id = ?
             ORDER BY json_extract(i.payload_json, '$.recorded_at') DESC LIMIT ?"
        ),
        (id, limit as i64),
        stored,
    )?;
    rows.iter().map(|row| Ok(open_incident(tx, row)?.incident)).collect()
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Resolution {
    incident_id: String,
    decision_sha256: String,
    proof: Proof,
}

/// Changes a person closed. A closing that does not check out must never reopen a source, so
/// each one is read again together with its decision and its proof.
fn closed(tx: &Tx, id: &str) -> Result<BTreeSet<String>> {
    let rows = tx.all(
        "SELECT r.payload_json, r.sha256, r.incident_id, r.decision_revision
         FROM source_resolution r JOIN source_incident i USING (incident_id)
         WHERE i.capability_id = ?1 AND r.capability_id = ?1 LIMIT ?2",
        (id, CLOSED as i64 + 1),
        |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, String>(2)?,
                row.get::<_, i64>(3)?,
            ))
        },
    )?;
    if rows.len() > CLOSED {
        return Err(too_many());
    }
    let mut closed = BTreeSet::new();
    for (text, sha, incident, revision) in rows {
        let resolution: Resolution = serde_json::from_str(&text).map_err(|_| unresolved())?;
        let decision = decision::latest(tx, id, Some(revision))?.ok_or_else(unresolved)?;
        let agrees = sha256(&text) == sha
            && resolution.incident_id == incident
            && resolution.proof.incident_ids.contains(&incident)
            && resolution.decision_sha256 == decision.sha256
            && decision.action == Action::Restore;
        if !agrees {
            return Err(unresolved());
        }
        let mut proven = Vec::new();
        for incident in &resolution.proof.incident_ids {
            let row = tx
                .one(&format!("{ROW} WHERE i.incident_id = ?"), [incident], stored)?
                .ok_or_else(unresolved)?;
            proven.push(open_incident(tx, &row)?);
        }
        check_proof(&proven, Some(&resolution.proof), decision.decided_at)
            .map_err(|_| unresolved())?;
        closed.insert(incident);
    }
    Ok(closed)
}

/// Checks that a proof covers exactly the open changes and was taken just before `now`.
pub(crate) fn check_proof(open: &[Active], proof: Option<&Proof>, now: At) -> Result<()> {
    let Some(proof) = proof else {
        return if open.is_empty() { Ok(()) } else { Err(no_evidence()) };
    };
    let ids: Vec<&String> = open.iter().map(|item| &item.incident.incident_id).collect();
    if open.is_empty()
        || proof.snapshot_sha256 != snapshot(open)
        || proof.incident_ids.iter().collect::<Vec<_>>() != ids
    {
        return Err(changed());
    }
    let within = |at: At| proof.started_at <= at && at <= proof.completed_at;
    let fresh = now - CURRENT <= proof.started_at
        && proof.started_at <= proof.completed_at
        && proof.completed_at <= now
        && proof.sources.iter().all(|source| within(source.observed_at))
        && open.iter().all(|item| item.latest_observation.observed_at <= proof.started_at);
    let expected: BTreeSet<[&str; 4]> =
        open.iter().map(|item| item.incident.first_observation.binding()).collect();
    let given: BTreeSet<[&str; 4]> = proof.sources.iter().map(SourceProof::binding).collect();
    let repaired = open.iter().all(|item| {
        let failure = &item.incident.first_observation;
        proof
            .sources
            .iter()
            .find(|source| source.source_id == failure.source_id)
            .is_some_and(|source| source.repairs(failure))
    });
    if fresh && expected == given && repaired { Ok(()) } else { Err(no_evidence()) }
}

/// Saves what a reader saw. The source closes for everyone in the same transaction.
///
/// Only internal work may report, with `Actor::system("source-monitor")`, so nobody can close a
/// source by claiming that it broke.
pub fn record(tx: &Tx, seen: &Failure) -> Result<Incident> {
    if tx.principal_id()? != Actor::SYSTEM || tx.actor().tenant.is_some() {
        return Err(Error::forbidden(
            "SOURCE_MONITOR_REQUIRED",
            "Solo Traza registra los cambios de formato que detecta.",
        ));
    }
    let id = &seen.capability_id;
    if !seen.is_damage()
        && let Some(known) = replayed(tx, seen)?
    {
        return Ok(known);
    }
    if seen.observed_at > tx.now() || seen.observed_at < tx.now() - CURRENT {
        return Err(Error::invalid(
            "SOURCE_INCIDENT_TIME_INVALID",
            "Lo que se observó ya no es reciente.",
        ));
    }
    let open = active(tx, id)?;
    let fingerprint = seen.fingerprint();
    let same =
        open.iter().find(|item| item.incident.first_observation.fingerprint() == fingerprint);
    let incident = match same {
        Some(item) => item.incident.clone(),
        None if open.len() >= OPEN => return Err(too_many()),
        None => start(tx, seen, &fingerprint)?,
    };
    if seen.is_damage() {
        return Ok(incident);
    }
    let text = canonical(seen);
    tx.run(
        "INSERT INTO source_schema_observation (observation_id, incident_id, sha256, payload_json)
         VALUES (?, ?, ?, ?)",
        (&seen.observation_id, &incident.incident_id, sha256(&text), text),
    )?;
    Ok(incident)
}

/// The change this exact observation already reported.
fn replayed(tx: &Tx, seen: &Failure) -> Result<Option<Incident>> {
    let row = tx.one(
        "SELECT payload_json, sha256, observation_id, incident_id FROM source_schema_observation
         WHERE observation_id = ?",
        [&seen.observation_id],
        |row| Ok(((row.get(0)?, row.get(1)?, row.get(2)?), row.get::<_, String>(3)?)),
    )?;
    let Some((known, incident)) = row else { return Ok(None) };
    if observation(known).ok_or_else(damaged)? != *seen {
        return Err(Error::conflict(
            "SOURCE_INCIDENT_REPLAY_MISMATCH",
            "Esa observación ya se guardó con otro contenido.",
        ));
    }
    let row = tx
        .one(&format!("{ROW} WHERE i.incident_id = ?"), [incident], stored)?
        .ok_or_else(damaged)?;
    Ok(Some(open_incident(tx, &row)?.incident))
}

fn start(tx: &Tx, seen: &Failure, fingerprint: &str) -> Result<Incident> {
    let mut incident = Incident {
        incident_id: tx.id("source-incident"),
        first_observation: seen.clone(),
        recorded_at: tx.now(),
        sha256: String::new(),
    };
    let (payload, sha256) = sealed(&incident, "sha256")?;
    incident.sha256 = sha256;
    let (table, event, reason) = if seen.is_damage() {
        (
            "source_file_incident",
            "source_integrity.quarantined",
            "verified_retained_artifact_mismatch",
        )
    } else {
        ("source_schema_incident", "source_schema.quarantined", "verified_source_schema_change")
    };
    tx.run(
        &format!("INSERT INTO {table} VALUES (?, ?, ?, ?, ?)"),
        (&incident.incident_id, fingerprint, &seen.capability_id, &incident.sha256, payload),
    )?;
    tx.audit(
        Event::new(event, "audit:append", "source_capability", &seen.capability_id)
            .reason(reason)
            .meta("incident_id", &incident.incident_id)
            .meta("sha256", &incident.sha256)
            .meta("source_id", &seen.source_id),
    )?;
    Ok(incident)
}

/// Closes every open change of a source with the decision that reopens it.
pub(crate) fn resolve(tx: &Tx, decision: &Decision, proof: &Proof) -> Result<()> {
    // The earlier application cannot check how a file was proven whole. It keeps the source
    // closed until somebody opens it there.
    let about_files = proof.sources.iter().any(|source| source.verified.is_some());
    let table = if about_files { "source_file_resolution" } else { "source_schema_resolution" };
    for incident in &proof.incident_ids {
        let text = canonical(&Resolution {
            incident_id: incident.clone(),
            decision_sha256: decision.sha256.clone(),
            proof: proof.clone(),
        });
        tx.run(
            &format!("INSERT INTO {table} VALUES (?, ?, ?, ?, ?)"),
            (incident, &decision.capability_id, decision.revision, sha256(&text), text),
        )?;
    }
    Ok(())
}
