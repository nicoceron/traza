//! What happened every time someone tried to load a layer.
//!
//! An attempt is a short chain of sealed records: it is admitted, perhaps it observes that the
//! source changed, it prepares an edition, and it ends published or interrupted. Each record
//! carries the digest of the previous one and is never changed.

use serde::{Deserialize, Serialize};
use traza_db::Tx;
use traza_kit::{At, Error, Result, canon, choice, digest};

use crate::{layers::Layer, manifest::Manifest};

const VERSION: &str = "city-geo-refresh/1";
/// Attempts people see for each layer.
pub const SHOWN: usize = 20;

choice! {
    pub enum Phase {
        Admitted = "admitted" => "Empezada",
        Observed = "observed" => "La fuente cambió",
        Prepared = "prepared" => "Lista para publicar",
        Published = "published" => "Publicada",
        Interrupted = "interrupted" => "Interrumpida sin publicar",
    }
}

impl Phase {
    /// Nobody has said yet how the attempt ended.
    pub const fn is_open(self) -> bool {
        matches!(self, Self::Admitted | Self::Observed | Self::Prepared)
    }
}

/// Names one exact edition.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Reference {
    pub layer_id: String,
    pub revision_id: String,
    pub manifest_sha256: String,
}

impl From<&Manifest> for Reference {
    fn from(manifest: &Manifest) -> Self {
        Self {
            layer_id: manifest.layer_id.clone(),
            revision_id: manifest.revision_id.clone(),
            manifest_sha256: manifest.sha256.clone(),
        }
    }
}

/// The columns and geometry a layer needs from its source.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Structure {
    pub required_fields: Vec<String>,
    pub geometry_type: String,
}

impl Structure {
    pub fn of(layer: &Layer) -> Self {
        let mut required_fields = layer.source_columns();
        required_fields.sort();
        let kind = if layer.points { "esriGeometryPoint" } else { "esriGeometryPolygon" };
        Self { required_fields, geometry_type: kind.into() }
    }
}

/// How the source looked when it no longer had what the layer needs.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Observation {
    pub schema_version: String,
    pub run_id: String,
    pub layer_id: String,
    pub spec_sha256: String,
    pub source_url: String,
    pub source_layer_id: i64,
    pub expected: Structure,
    pub expected_schema_sha256: String,
    pub observed_schema_sha256: String,
    pub observed_geometry: String,
    pub missing_fields: Vec<String>,
    pub response_sha256: String,
    pub response_bytes: u64,
    pub observed_at: At,
    pub code: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Attempt {
    pub schema_version: String,
    pub run_id: String,
    pub layer_id: String,
    pub spec_sha256: String,
    pub started_at: At,
    pub recorded_at: At,
    pub phase: Phase,
    /// Edition in use when the attempt began.
    pub prior: Option<Reference>,
    pub candidate: Option<Reference>,
    pub previous_sha256: Option<String>,
    pub code: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_observation: Option<Observation>,
    pub sha256: String,
}

pub(super) fn admit(tx: &Tx, layer: &Layer, prior: Option<Reference>) -> Result<Attempt> {
    let id = tx.id("");
    let short = &digest(&id)[..12];
    store(
        tx,
        Attempt {
            schema_version: VERSION.into(),
            run_id: format!("geo-{}-{short}", layer.id),
            layer_id: layer.id.clone(),
            spec_sha256: layer.digest(),
            started_at: tx.now(),
            recorded_at: tx.now(),
            phase: Phase::Admitted,
            prior,
            candidate: None,
            previous_sha256: None,
            code: None,
            source_observation: None,
            sha256: String::new(),
        },
    )
}

pub(super) fn observe(tx: &Tx, last: &Attempt, mut seen: Observation) -> Result<Attempt> {
    seen.run_id.clone_from(&last.run_id);
    let code = Some(seen.code.clone());
    let source_observation = Some(seen);
    follow(tx, last, Attempt { phase: Phase::Observed, code, source_observation, ..last.clone() })
}

pub(super) fn prepare(tx: &Tx, last: &Attempt, candidate: Reference) -> Result<Attempt> {
    let candidate = Some(candidate);
    follow(tx, last, Attempt { phase: Phase::Prepared, candidate, ..last.clone() })
}

pub(super) fn publish(tx: &Tx, last: &Attempt, code: Option<&str>) -> Result<Attempt> {
    let code = code.map(str::to_owned);
    follow(tx, last, Attempt { phase: Phase::Published, code, ..last.clone() })
}

pub(super) fn interrupt(tx: &Tx, last: &Attempt, code: &str) -> Result<Attempt> {
    let code = Some(code.to_owned());
    follow(tx, last, Attempt { phase: Phase::Interrupted, code, ..last.clone() })
}

fn follow(tx: &Tx, last: &Attempt, next: Attempt) -> Result<Attempt> {
    let previous_sha256 = Some(last.sha256.clone());
    // The clock of the computer may have been set back in between.
    let recorded_at = tx.now().max(last.recorded_at);
    store(tx, Attempt { previous_sha256, recorded_at, ..next })
}

fn store(tx: &Tx, attempt: Attempt) -> Result<Attempt> {
    tx.require("audit:append")?;
    let (value, sha256) = canon::seal(serde_json::to_value(&attempt)?, "sha256");
    tx.run(
        "INSERT INTO geo_refresh (run_id, layer_id, phase, sha256, payload_json)
         VALUES (?, ?, ?, ?, ?)",
        (&attempt.run_id, &attempt.layer_id, attempt.phase, &sha256, value.to_string()),
    )?;
    Ok(Attempt { sha256, ..attempt })
}

/// The last record of each attempt, newest attempt first. Every chain is proven on the way.
pub(super) fn latest(tx: &Tx, layer: &Layer) -> Result<Vec<Attempt>> {
    let texts: Vec<String> = tx.values(
        "SELECT payload_json FROM geo_refresh WHERE run_id IN (
            SELECT run_id FROM geo_refresh WHERE layer_id = ?1 AND phase = 'admitted'
            ORDER BY sequence DESC LIMIT ?2)
         ORDER BY sequence",
        (&layer.id, SHOWN as i64),
    )?;
    let mut found: Vec<Attempt> = Vec::new();
    for text in texts {
        let next: Attempt = serde_json::from_str(&text).map_err(|_| damaged())?;
        canon::verify_sealed(&text, "sha256", &next.sha256).map_err(|_| damaged())?;
        match found.iter_mut().find(|known| known.run_id == next.run_id) {
            Some(last) if next.previous_sha256.as_ref() == Some(&last.sha256) => *last = next,
            None if next.previous_sha256.is_none() => found.push(next),
            _ => return Err(damaged()),
        }
    }
    found.reverse();
    Ok(found)
}

fn damaged() -> Error {
    Error::integrity(
        "GEO_REFRESH_RECORD_INVALID",
        "El historial de cargas de esta capa no pasó la verificación.",
    )
}
