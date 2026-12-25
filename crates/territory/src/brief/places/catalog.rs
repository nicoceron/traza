//! What the DANE release offers for one place: tables, figures, periods and what is published.

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_kit::{Error, Result, canonical, digest, sha256};

use crate::{
    dane::{self, RowKey, Scope, Table},
    labels::{LIMITATIONS, difference_label, field_label, unit_label},
    places::{self, Level, Place, Unit},
};

const SCHEMA: &str = "dane-profile-catalog/1";

/// What can be chosen for one place.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Catalog {
    pub schema_version: String,
    pub provider_version: String,
    pub artifact_sha256: String,
    pub geography: Unit,
    pub geography_version_json: String,
    pub as_of: Option<NaiveDate>,
    pub groups: Vec<Group>,
    pub limitations: Vec<String>,
    pub sha256: String,
}

/// One table for one place, before choosing anything from it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Group {
    pub projection_id: String,
    pub label: String,
    pub serving_scope: Scope,
    pub statistical_scope: String,
    pub definition_sha256: String,
    pub meaning_sha256: String,
    pub supplement_sha256: String,
    pub measures: Vec<GroupMeasure>,
    /// Periods the table covers in any place.
    pub periods: Vec<String>,
    pub dimensions: Vec<Dimension>,
    /// What exists for this place. None at all means it is not published here.
    pub observations: Vec<RowKey>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GroupMeasure {
    pub field: String,
    pub label: String,
    pub unit: String,
    pub difference_unit: String,
    pub nullable: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Dimension {
    pub value: String,
    pub label: String,
}

/// A department or municipality of the published list.
pub fn chosen(geography_id: &str) -> Result<&'static Place> {
    let place = places::get(geography_id).filter(|place| place.id() == geography_id);
    let place = place.ok_or_else(|| {
        Error::missing(
            "GEOGRAPHY_VERSION_UNIT_NOT_FOUND",
            "Ese lugar no está en la división oficial del DANE con corte del 30 de diciembre de 2024.",
        )
    })?;
    if place.level == Level::Center {
        return Err(Error::invalid(
            "PROFILE_BRIEF_GEOGRAPHY_INVALID",
            "Las estadísticas existen para departamentos y municipios, no para centros poblados.",
        ));
    }
    Ok(place)
}

/// What the release offers for a place, for its department or municipality level.
pub fn catalog(place: &Place, as_of: Option<NaiveDate>) -> Result<Catalog> {
    let groups: Vec<Group> = dane::release()
        .tables
        .iter()
        .filter(|table| table.serves(place.level))
        .map(|table| group(table, place, as_of))
        .collect();
    traza_cases::seal(&json!({
        "schema_version": SCHEMA,
        "provider_version": dane::PROVIDER,
        "artifact_sha256": dane::release().sha256,
        "geography": place.unit(),
        "geography_version_json": canonical(&places::CURRENT),
        "as_of": as_of,
        "groups": groups,
        "limitations": LIMITATIONS,
        "sha256": "",
    }))
}

fn group(table: &Table, place: &Place, as_of: Option<NaiveDate>) -> Group {
    let measures = table.measures.iter().map(|measure| GroupMeasure {
        field: measure.field.clone(),
        label: field_label(&measure.field).into(),
        unit: unit_label(&measure.unit).into(),
        difference_unit: difference_label(&measure.unit).into(),
        nullable: measure.nullable,
    });
    let dimensions = if table.dimension.is_some() { table.dimensions(as_of) } else { Vec::new() };
    let mut observations: Vec<RowKey> =
        table.rows(place, as_of).iter().map(|row| table.key(row)).collect();
    observations.sort();
    Group {
        projection_id: table.id.into(),
        label: table.label.into(),
        serving_scope: table.scope(),
        statistical_scope: table.statistical_scope.clone(),
        definition_sha256: sha256(table.definition_text),
        meaning_sha256: sha256(table.meaning_text),
        supplement_sha256: digest(&table.method()),
        measures: measures.collect(),
        periods: table.periods(as_of),
        dimensions: dimensions
            .into_iter()
            .map(|(value, label)| Dimension { value, label })
            .collect(),
        observations,
    }
}
