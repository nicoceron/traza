//! Asking the portal, on request, whether the directory of companies still has the columns that
//! Traza needs. Every question is admitted first and leaves a receipt.

use chrono::TimeDelta;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::{Actor, Key, Row, Tx, rusqlite, sealed};
use traza_kit::{At, Error, Kind, Result, canon, choice, digest};
use traza_net::{Access, Lake, Net};
use traza_web::App;

use crate::{
    capability::DIRECTORY,
    check::{self, Found},
    incident::{self, Incident, SourceProof},
    reader::COMPANIES,
};

/// How long a question may take before it counts as interrupted.
const LEASE: TimeDelta = TimeDelta::seconds(60);
const HOURLY: usize = 20;

/// Which reader the question is about.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
struct Binding {
    capability_id: String,
    source_id: String,
    producer_version: String,
    expected_schema_sha256: String,
}

impl Binding {
    fn directory() -> Self {
        Self {
            capability_id: DIRECTORY.into(),
            source_id: COMPANIES.identity(),
            producer_version: COMPANIES.version.into(),
            expected_schema_sha256: COMPANIES.schema_sha256(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Admission {
    #[serde(flatten)]
    binding: Binding,
    pub schema_version: String,
    pub operation_key_sha256: String,
    pub request_sha256: String,
    pub tenant_id: String,
    pub principal_id: String,
    pub incident_snapshot_sha256: Option<String>,
    pub admitted_at: At,
    pub lease_expires_at: At,
    pub sha256: String,
}

choice! {
    pub enum Outcome {
        Verified = "verified" => "Sin cambios que importen",
        Drift = "drift" => "Cambió de formato",
        Failed = "failed" => "No se pudo comprobar",
        Interrupted = "interrupted" => "Quedó a medias",
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Answer {
    pub schema_version: String,
    pub admission_sha256: String,
    pub state: Outcome,
    pub proof: Option<SourceProof>,
    pub incident: Option<Incident>,
    pub error_code: Option<String>,
    pub completed_at: At,
    pub sha256: String,
}

/// A question and what came of it.
#[derive(Debug, Clone, Serialize)]
pub struct Probe {
    pub admission: Admission,
    pub result: Option<Answer>,
    pub lease_expired: bool,
}

fn damaged() -> Error {
    Error::integrity(
        "SOURCE_PROBE_INVALID",
        "El registro de esta comprobación cambió después de guardarse.",
    )
}

type Stored = ((String, String), Option<(String, String)>);

const ROW: &str = "SELECT a.payload_json, a.sha256, r.payload_json, r.sha256
    FROM source_schema_probe_admission a
    LEFT JOIN source_schema_probe_result r ON r.admission_sha256 = a.sha256";

fn stored(row: &Row) -> rusqlite::Result<Stored> {
    let answer = row.get::<_, Option<String>>(2)?.zip(row.get(3)?);
    Ok(((row.get(0)?, row.get(1)?), answer))
}

fn open(tx: &Tx, ((text, sha), answer): Stored) -> Result<Probe> {
    let whole =
        |text: &str, sha: &str| canon::verify_sealed(text, "sha256", sha).map_err(|_| damaged());
    whole(&text, &sha)?;
    let admission: Admission = serde_json::from_str(&text).map_err(|_| damaged())?;
    let result: Option<Answer> = match answer {
        Some((text, sha)) => {
            whole(&text, &sha)?;
            Some(serde_json::from_str(&text).map_err(|_| damaged())?)
        }
        None => None,
    };
    let lease_expired = result.is_none() && tx.now() >= admission.lease_expires_at;
    Ok(Probe { admission, result, lease_expired })
}

/// What came of the question asked with a key.
pub fn find(tx: &Tx, key: &str) -> Result<Probe> {
    tx.require("source:operate")?;
    let row = tx.one(
        &format!("{ROW} WHERE a.tenant_id = ? AND a.key_hash = ?"),
        (tx.tenant()?, digest(&key)),
        stored,
    )?;
    let Some(row) = row else {
        return Err(Error::missing("SOURCE_PROBE_NOT_FOUND", "Esa comprobación no existe."));
    };
    let probe = open(tx, row)?;
    if probe.admission.principal_id != tx.principal_id()? {
        return Err(Error::conflict(
            "SOURCE_PROBE_ACTOR_MISMATCH",
            "Esa comprobación la pidió otra persona.",
        ));
    }
    Ok(probe)
}

/// The last question anybody asked.
pub fn latest(tx: &Tx) -> Result<Option<Probe>> {
    tx.require("source:operate")?;
    let row = tx.one(&format!("{ROW} ORDER BY a.admitted_at DESC LIMIT 1"), [], stored)?;
    row.map(|row| open(tx, row)).transpose()
}

/// Reserves the right to ask once. Returns the question and whether it still has to be asked.
fn admit(tx: &Tx, key: &Key) -> Result<(Probe, bool)> {
    tx.require("source:operate")?;
    let binding = Binding::directory();
    let request = digest(&json!({"binding": binding, "incident_snapshot_sha256": null}));
    match find(tx, key.as_str()) {
        Ok(known) if known.admission.request_sha256 == request => return Ok((known, false)),
        Ok(_) => {
            return Err(Error::conflict(
                "SOURCE_PROBE_REQUEST_MISMATCH",
                "Esa clave ya se usó para otra comprobación.",
            ));
        }
        Err(error) if error.kind() == Kind::NotFound => {}
        Err(error) => return Err(error),
    }
    room(tx)?;
    let mut admission = Admission {
        binding,
        schema_version: "directory-schema-probe-admission/1".into(),
        operation_key_sha256: digest(&key.as_str()),
        request_sha256: request,
        tenant_id: tx.tenant()?.into(),
        principal_id: tx.principal_id()?.into(),
        incident_snapshot_sha256: None,
        admitted_at: tx.now(),
        lease_expires_at: tx.now() + LEASE,
        sha256: String::new(),
    };
    let (payload, sha256) = sealed(&admission, "sha256")?;
    admission.sha256 = sha256;
    tx.run(
        "INSERT INTO source_schema_probe_admission VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            &admission.tenant_id,
            &admission.operation_key_sha256,
            &admission.principal_id,
            &admission.request_sha256,
            admission.admitted_at,
            admission.lease_expires_at,
            &admission.sha256,
            payload,
        ),
    )?;
    Ok((Probe { admission, result: None, lease_expired: false }, true))
}

/// One question at a time, one per minute and twenty per hour, for the whole installation.
fn room(tx: &Tx) -> Result<()> {
    let rows = tx.all(
        &format!("{ROW} WHERE a.admitted_at > ?"),
        [tx.now() - TimeDelta::hours(1)],
        stored,
    )?;
    let past = rows.into_iter().map(|row| open(tx, row)).collect::<Result<Vec<_>>>()?;
    if past.iter().any(|probe| probe.result.is_none() && !probe.lease_expired) {
        return Err(Error::conflict(
            "SOURCE_PROBE_ACTIVE",
            "Otra comprobación está en curso. Espera a que termine.",
        ));
    }
    if past.iter().any(|probe| probe.admission.admitted_at > tx.now() - LEASE) {
        return Err(Error::rate_limited(
            "SOURCE_PROBE_COOLDOWN",
            "La fuente se comprobó hace menos de un minuto. Espera un momento.",
        ));
    }
    if past.len() >= HOURLY {
        return Err(Error::rate_limited(
            "SOURCE_PROBE_BUDGET",
            "Ya se hicieron todas las comprobaciones de esta hora.",
        ));
    }
    Ok(())
}

/// Asks the portal once. A change that Traza cannot work with closes the directory for everyone.
pub async fn ask(app: &App, actor: &Actor, key: &Key) -> Result<Probe> {
    let lake = app.get::<Lake>();
    if lake.net().access() == Access::Off {
        return Err(Net::off());
    }
    let (probe, admitted) = app.db.write(actor, |tx| admit(tx, key))?;
    if admitted {
        let admission = probe.admission;
        let seen = check::published(lake, &COMPANIES).await;
        app.db.write(&check::monitor(), |tx| {
            let found = seen.map(|seen| Found {
                table: &COMPANIES,
                changes: COMPANIES.compare(&seen.columns),
                seen,
            });
            finish(tx, &admission, found)
        })?;
    }
    // The answer may have closed the directory, but only somebody who still may ask reads it.
    app.db.read(actor, |tx| find(tx, key.as_str()))
}

fn finish(tx: &Tx, admission: &Admission, found: Result<Found>) -> Result<()> {
    let (mut proof, mut incident, mut code) = (None, None, None);
    // Somebody closed it as interrupted while the portal was answering. What the portal said
    // about its columns still counts.
    let closed = tx.exists(
        "SELECT 1 FROM source_schema_probe_result WHERE admission_sha256 = ?",
        [&admission.sha256],
    )?;
    match found {
        Ok(found) => {
            check::remember(tx, &found.seen)?;
            let observation = format!("directory-probe-{}", admission.sha256);
            match check::failure(DIRECTORY, &found, observation) {
                Some(failure) => incident = Some(incident::record(tx, &failure)?),
                None => proof = Some(verified(admission, &found)),
            }
        }
        Err(error) => code = Some(error.code().to_owned()),
    }
    if closed {
        return Ok(());
    }
    if tx.now() >= admission.lease_expires_at {
        return conclude(tx, admission, None, None, Some("SOURCE_PROBE_INTERRUPTED".into()));
    }
    conclude(tx, admission, proof, incident, code)
}

fn verified(admission: &Admission, found: &Found) -> SourceProof {
    let Binding { capability_id, source_id, producer_version, expected_schema_sha256 } =
        admission.binding.clone();
    SourceProof {
        capability_id,
        source_id,
        producer_version,
        expected_schema_sha256,
        revision_id: None,
        manifest_sha256: None,
        response_sha256: Some(found.seen.sha256.clone()),
        observed_at: found.seen.observed_at,
        verified: None,
    }
}

fn conclude(
    tx: &Tx,
    admission: &Admission,
    proof: Option<SourceProof>,
    incident: Option<Incident>,
    error_code: Option<String>,
) -> Result<()> {
    let state = match (&proof, &incident, error_code.as_deref()) {
        (Some(_), _, _) => Outcome::Verified,
        (_, Some(_), _) => Outcome::Drift,
        (_, _, Some("SOURCE_PROBE_INTERRUPTED")) => Outcome::Interrupted,
        _ => Outcome::Failed,
    };
    let answer = Answer {
        schema_version: "directory-schema-probe-result/1".into(),
        admission_sha256: admission.sha256.clone(),
        state,
        proof,
        incident,
        error_code,
        completed_at: tx.now(),
        sha256: String::new(),
    };
    let (payload, sha256) = sealed(&answer, "sha256")?;
    tx.run(
        "INSERT INTO source_schema_probe_result VALUES (?, ?, ?)",
        (&admission.sha256, sha256, payload),
    )?;
    Ok(())
}

/// Closes a question whose answer never arrived.
pub fn reconcile(tx: &Tx, key: &str) -> Result<Probe> {
    let probe = find(tx, key)?;
    if probe.lease_expired {
        conclude(tx, &probe.admission, None, None, Some("SOURCE_PROBE_INTERRUPTED".into()))?;
    }
    find(tx, key)
}
