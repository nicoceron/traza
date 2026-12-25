//! What DANE publishes about one place, each table with its own scope, period and source.

use chrono::{NaiveDate, NaiveTime};
use serde::{Deserialize, Serialize};
use serde_json::{json, value::RawValue};
use traza_kit::{At, Error, Result, Str, choice, digest};

use crate::{
    dane::{self, ColumnNote, Table},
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

choice! {
    /// What a proof points to.
    pub enum ProofKind {
        Source = "source_revision" => "Publicación de la fuente",
        Manifest = "source_manifest" => "Lista de archivos de la fuente",
        Query = "query_execution" => "Consulta",
        Observation = "metric_observation" => "Cifra",
        Passage = "document_chunk" => "Parte de un documento",
        Review = "review_decision" => "Revisión",
        Report = "report_artifact" => "Informe",
    }
}

/// Something that proves a figure or a decision, such as the publication behind a table.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Proof {
    pub access_class: Str<1, 80>,
    #[serde(default)]
    pub as_of: Option<At>,
    pub evidence_id: Str<1, 300>,
    pub evidence_type: ProofKind,
    pub label: Str<1, 1000>,
    pub object_id: Str<1, 300>,
    #[serde(default)]
    pub source_revision_id: Option<Str<1, 300>>,
    #[serde(default)]
    pub uri: Option<Str<1, 2000>>,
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
        .flat_map(|metric| metric.evidence.iter().filter_map(Proof::revision))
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
        evidence: proofs(table).collect(),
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

/// The publications behind a table, most important first.
pub fn proofs(table: &'static Table) -> impl Iterator<Item = Proof> {
    table.sources().map(|(key, source)| {
        let id = format!("evidence-{}-{}", key.replace('_', "-"), &source.body_sha256[..24]);
        Proof {
            as_of: Some(At::new(source.retrieved_on.and_time(NaiveTime::MIN).and_utc())),
            ..Proof::published(&id, &source.source_revision_id, &source.title, &source.url)
        }
    })
}

impl Proof {
    /// A public revision of a source, with the address where it is.
    pub fn published(id: &str, revision: &str, label: &str, url: &str) -> Self {
        Self {
            access_class: Str::clip("PUBLIC"),
            as_of: None,
            evidence_id: Str::clip(id),
            evidence_type: ProofKind::Source,
            label: Str::clip(label),
            object_id: Str::clip(revision),
            source_revision_id: Some(Str::clip(revision)),
            uri: Some(Str::clip(url)),
        }
    }

    pub fn revision(&self) -> Option<String> {
        self.source_revision_id.as_ref().map(ToString::to_string)
    }
}
