//! The record that accompanies every published edition: what it is, where it was read, how every
//! source row was accounted for and the digest of what was kept.

use std::collections::BTreeMap;

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use traza_kit::{At, Error, Result, canon};

use crate::layers::{City, Field, Layer, Meaning, Reading, Table, Theme};

pub const VERSION: &str = "city-geo-layer/1";
/// How a record says that its rows were invented. The words are sealed with the rest, so they go
/// wherever the edition is quoted.
pub const SAMPLE: &str = "Son datos de muestra, inventados para probar el mapa.";

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Manifest {
    pub schema_version: String,
    pub layer_id: String,
    pub revision_id: String,
    /// Digest of the definition the edition was built with.
    pub spec_sha256: String,
    pub city: CityRecord,
    pub theme: Theme,
    pub analytics: Reading,
    pub title: String,
    pub description: String,
    pub geometry_kind: String,
    pub source: Publication,
    pub fields: Vec<FieldRecord>,
    pub acquisition: Acquisition,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub table_join: Option<Join>,
    pub features: FeatureRecord,
    pub tiles: TileRecord,
    pub quality: Quality,
    pub method_notes: Vec<String>,
    pub built_at: At,
    pub sha256: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CityRecord {
    pub city_id: String,
    pub name: String,
    pub divipola: String,
    pub bounds: [f64; 4],
    pub center: [f64; 2],
}

impl From<&City> for CityRecord {
    fn from(city: &City) -> Self {
        Self {
            city_id: city.id.into(),
            name: city.name.into(),
            divipola: city.divipola.into(),
            bounds: city.bounds,
            center: city.center,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FieldRecord {
    pub name: String,
    pub source_field: String,
    pub label: String,
    pub kind: Meaning,
    pub unit: Option<String>,
    pub categories: Option<BTreeMap<String, String>>,
}

impl From<&Field> for FieldRecord {
    fn from(field: &Field) -> Self {
        let text = |(key, label): &(&str, &str)| ((*key).to_owned(), (*label).to_owned());
        Self {
            name: field.name.clone(),
            source_field: field.source.clone(),
            label: field.label.clone(),
            kind: field.meaning,
            unit: field.unit.map(str::to_owned),
            categories: (!field.categories.is_empty())
                .then(|| field.categories.iter().map(text).collect()),
        }
    }
}

/// What the publisher says about a source.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Publication {
    pub title: String,
    pub publisher: String,
    pub service_url: String,
    pub landing_page: String,
    pub terms_url: Option<String>,
    pub scope_filter: String,
    pub content_period: String,
    pub content_date: Option<NaiveDate>,
}

/// Proof that the source did not change while it was being read.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Acquisition {
    pub source_metadata_sha256: String,
    pub count_before: u64,
    pub count_after: u64,
    pub pages: u64,
    pub page_receipts_sha256: String,
    pub retrieved_from: At,
    pub retrieved_to: At,
}

/// How a published table was joined, one to one, to the limits of its zones.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Join {
    pub schema_version: String,
    pub table_url: String,
    pub table_sha256: String,
    pub table_bytes: u64,
    pub sheet: String,
    pub projection_year: i64,
    pub population_scope: String,
    pub input_rows: u64,
    pub selected_rows: u64,
    pub matched_rows: u64,
    pub table_join_field: String,
    pub boundary_join_field: String,
    pub normalization: String,
    pub parser: String,
    pub parser_warnings: Vec<String>,
    pub boundary_source: Publication,
    pub boundary_acquisition: Acquisition,
}

impl Join {
    pub fn new(table: &Table, layer: &Layer, acquisition: &Acquisition) -> Result<Self> {
        Ok(Self {
            schema_version: "sdp-upz-population-join/1".into(),
            table_url: table.url.into(),
            table_sha256: table.sha256.into(),
            table_bytes: table.bytes,
            sheet: table.sheet.into(),
            projection_year: table.year,
            population_scope: table.scope.into(),
            input_rows: table.input_rows as u64,
            selected_rows: table.zones as u64,
            matched_rows: table.zones as u64,
            table_join_field: "Código UPZ".into(),
            boundary_join_field: table.code_field.into(),
            normalization: "decimal_integer_code".into(),
            parser: "P08/spreadsheet/1.0.0".into(),
            parser_warnings: vec!["FORMULAS_USE_CACHED_VALUES".into()],
            boundary_source: serde_json::from_value(layer.source.describe())?,
            boundary_acquisition: acquisition.clone(),
        })
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FeatureRecord {
    pub row_count: u64,
    pub bounds: Option<[f64; 4]>,
    pub bytes: u64,
    /// Digest of the content of every row, in order.
    pub sha256: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TileRecord {
    pub layer_name: String,
    pub min_zoom: u8,
    pub max_zoom: u8,
    pub properties: Vec<String>,
    pub tile_count: u64,
    pub feature_instances: u64,
    pub max_tile_bytes: u64,
    pub bytes: u64,
    pub sha256: String,
}

/// Every source row is either kept or left out for a stated reason.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Quality {
    pub source_rows: u64,
    pub retained: u64,
    pub unparseable_geometry: u64,
    pub wrong_geometry_type: u64,
    pub collapsed_geometry: u64,
    pub outside_city_bounds: u64,
    pub repaired_geometry: u64,
    pub values_out_of_range: BTreeMap<String, u64>,
    pub values_missing: BTreeMap<String, u64>,
}

impl Quality {
    /// Rows that were left out.
    pub fn left_out(&self) -> u64 {
        self.unparseable_geometry
            + self.wrong_geometry_type
            + self.collapsed_geometry
            + self.outside_city_bounds
    }
}

impl Manifest {
    /// Seals a new record. The text is what gets stored, so its digest can always be repeated.
    pub fn seal(self) -> Result<(Self, String)> {
        self.check()?;
        let (value, _) = canon::seal(serde_json::to_value(&self)?, "sha256");
        let text = value.to_string();
        Ok((serde_json::from_value(value)?, text))
    }

    /// Reads a stored record and proves that it is the one that was sealed.
    pub fn open(text: &str) -> Result<Self> {
        let manifest: Self = serde_json::from_str(text).map_err(|error| {
            tracing::warn!(%error, "layer record unreadable");
            damaged()
        })?;
        canon::verify_sealed(text, "sha256", &manifest.sha256).map_err(|_| damaged())?;
        manifest.check()?;
        Ok(manifest)
    }

    fn check(&self) -> Result<()> {
        let quality = &self.quality;
        let counted = self.schema_version == VERSION
            && self.acquisition.count_before == self.acquisition.count_after
            && quality.source_rows == self.acquisition.count_after
            && quality.retained + quality.left_out() == quality.source_rows
            && quality.retained == self.features.row_count;
        let joined = match (&self.table_join, self.analytics) {
            (Some(join), Reading::PopulationZones) => {
                join.matched_rows == self.features.row_count
                    && join.boundary_acquisition == self.acquisition
                    && join.table_url == self.source.service_url
                    && quality.values_missing.is_empty()
                    && quality.values_out_of_range.is_empty()
            }
            (None, reading) => reading != Reading::PopulationZones,
            (Some(_), _) => false,
        };
        if counted && joined { Ok(()) } else { Err(damaged()) }
    }

    /// Whether these are invented data, which must never be mistaken for a real reading.
    pub fn is_sample(&self) -> bool {
        self.method_notes.iter().any(|note| note == SAMPLE)
    }

    /// Whether today's definition of the layer is the one this edition was built with.
    pub fn is_current(&self, layer: &Layer) -> bool {
        self.layer_id == layer.id && self.spec_sha256 == layer.digest()
    }
}

pub fn damaged() -> Error {
    Error::integrity(
        "GEO_LAYER_INTEGRITY",
        "Los datos guardados de esta capa no pasaron la verificación.",
    )
}
