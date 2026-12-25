//! What DANE publishes about one place, each table with its own scope, period and source.

use chrono::NaiveDate;
use serde::Serialize;
use serde_json::{json, value::RawValue};
use traza_kit::{At, Error, Result, digest};

use crate::{
    dane::{self, ColumnNote, Source, Table},
    places::{self, Place, Unit, Version},
};

/// Answer of `geographies.profile`.
#[derive(Debug, Serialize)]
pub struct Profile {
    pub geography: Unit,
    pub as_of: Option<NaiveDate>,
    pub metrics: Vec<Metric>,
    pub source_revision_ids: Vec<String>,
    pub boundary_version: Version,
    pub caveats: Vec<&'static str>,
}

/// One published table for the place, or for Colombia when that is all the source gives.
#[derive(Debug, Serialize)]
pub struct Metric {
    pub metric_version_id: &'static str,
    pub query_execution_id: String,
    pub columns: Vec<Column>,
    pub rows: Vec<&'static RawValue>,
    pub result_hash: Hash,
    pub evidence: Vec<Proof>,
    pub warnings: Vec<String>,
}

#[derive(Debug, Serialize)]
pub struct Column {
    accepted_values: Option<()>,
    description: String,
    logical_type: String,
    name: String,
    nullable: bool,
    privacy_class: &'static str,
    source_field: Option<()>,
}

#[derive(Debug, Serialize)]
pub struct Hash {
    algorithm: &'static str,
    hex_digest: String,
}

impl Hash {
    pub fn new(hex_digest: String) -> Self {
        Self { algorithm: "sha256", hex_digest }
    }
}

/// The publication behind a table.
#[derive(Debug, Serialize)]
pub struct Proof {
    access_class: &'static str,
    as_of: At,
    evidence_id: String,
    evidence_type: &'static str,
    label: String,
    object_id: String,
    source_revision_id: String,
    uri: String,
}

/// Everything the release holds about a department or municipality up to a day. A populated
/// center has no statistics of its own and answers with none.
pub fn profile(place: &Place, as_of: Option<NaiveDate>) -> Profile {
    let metrics: Vec<Metric> = dane::release()
        .tables
        .iter()
        .filter(|table| place.level != places::Level::Center && table.serves(place.level))
        .filter_map(|table| metric(table, place, as_of))
        .collect();
    let mut revisions: Vec<String> = metrics
        .iter()
        .flat_map(|metric| metric.evidence.iter().map(|proof| proof.source_revision_id.clone()))
        .chain([places::REVISION.to_owned()])
        .collect();
    revisions.sort();
    revisions.dedup();
    Profile {
        geography: place.unit(),
        as_of,
        metrics,
        source_revision_ids: revisions,
        boundary_version: places::CURRENT,
        // The list of places carries no outlines; maps use another publication.
        caveats: vec!["BOUNDARY_UNAVAILABLE_TABLE_FALLBACK_REQUIRED"],
    }
}

pub fn find(geography_id: &str, as_of: Option<NaiveDate>) -> Result<Profile> {
    Ok(profile(known(geography_id)?, as_of))
}

/// A place by its full published identifier.
pub fn known(geography_id: &str) -> Result<&'static Place> {
    places::get(geography_id).filter(|place| place.id() == geography_id).ok_or_else(|| {
        Error::missing(
            "GEOGRAPHY_UNIT_NOT_FOUND",
            "Ese lugar no está en la división oficial del DANE con corte del 30 de diciembre de 2024.",
        )
    })
}

fn metric(table: &'static Table, place: &Place, as_of: Option<NaiveDate>) -> Option<Metric> {
    let rows: Vec<&'static RawValue> =
        table.rows(place, as_of).into_iter().map(|row| row.text).collect();
    if rows.is_empty() {
        return None;
    }
    let hash = digest(&json!({
        "provider_version": dane::PROVIDER,
        "metric_version_id": table.id,
        "geography_code": place.code,
        "rows": rows,
    }));
    let mut warnings = table.definition.warnings.clone();
    warnings.sort();
    warnings.dedup();
    Some(Metric {
        metric_version_id: table.id,
        query_execution_id: format!("profile-{}", &hash[..32]),
        columns: table.definition.columns.iter().map(column).collect(),
        rows,
        result_hash: Hash::new(hash),
        evidence: table.sources().map(|(key, source)| proof(key, source)).collect(),
        warnings,
    })
}

fn column(note: &ColumnNote) -> Column {
    Column {
        accepted_values: None,
        description: note.description.clone(),
        logical_type: note.logical_type.clone(),
        name: note.name.clone(),
        nullable: note.nullable,
        privacy_class: "PUBLIC",
        source_field: None,
    }
}

fn proof(key: &str, source: &Source) -> Proof {
    Proof {
        access_class: "PUBLIC",
        as_of: At::new(source.retrieved_on.and_time(chrono::NaiveTime::MIN).and_utc()),
        evidence_id: format!("evidence-{}-{}", key.replace('_', "-"), &source.body_sha256[..24]),
        evidence_type: "source_revision",
        label: source.title.clone(),
        object_id: source.source_revision_id.clone(),
        source_revision_id: source.source_revision_id.clone(),
        uri: source.url.clone(),
    }
}
