//! What the fields of each source mean, written down so that a person can review it.

use std::sync::LazyLock;

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_kit::{choice, digest};

use crate::reader;

/// One description per line, each with its reading in plain Spanish.
const FILE: &str = include_str!("../data/contracts.jsonl");

choice! {
    pub enum Kind {
        Mapping = "projection_mapping" => "Campos que Traza lee",
        Extension = "source_extension" => "Tabla propia de la fuente",
        Contract = "source_semantic_contract" => "Ficha de la fuente",
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Unit {
    pub field: String,
    pub target: String,
    pub unit: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Receipt {
    pub label: String,
    pub url: Option<String>,
    pub sha256: Option<String>,
}

/// What a description says, in the words it was written with.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Facets {
    pub grain: Option<String>,
    pub units: Vec<Unit>,
    pub universe: Vec<String>,
    pub crosswalk: Vec<String>,
    pub partition: Vec<String>,
    pub time_basis: Vec<String>,
    pub evidence: Vec<Receipt>,
    pub warnings: Vec<String>,
}

/// One column and what it means.
#[derive(Debug, Clone, Deserialize)]
pub struct Field {
    pub field: String,
    pub meaning: String,
    pub unit: Option<String>,
}

/// The same description for people who do not read English or code.
#[derive(Debug, Clone, Deserialize)]
pub struct Reading {
    pub status: String,
    pub grain: Option<String>,
    pub fields: Vec<Field>,
    pub universe: Vec<String>,
    pub crosswalk: Vec<String>,
    pub partition: Vec<String>,
    pub time_basis: Vec<String>,
    pub warnings: Vec<String>,
    pub evidence: Vec<Receipt>,
}

impl Reading {
    /// The original words, for a description that changed after its reading was written.
    fn literal(facets: &Facets, status: &str) -> Self {
        let fields = facets.units.iter().map(|unit| Field {
            field: unit.field.clone(),
            meaning: unit.target.clone(),
            unit: unit.unit.clone(),
        });
        Self {
            status: status.into(),
            grain: facets.grain.clone(),
            fields: fields.collect(),
            universe: facets.universe.clone(),
            crosswalk: facets.crosswalk.clone(),
            partition: facets.partition.clone(),
            time_basis: facets.time_basis.clone(),
            warnings: facets.warnings.clone(),
            evidence: facets.evidence.clone(),
        }
    }
}

/// One reviewed description of a source and the groups of sources that rely on it.
#[derive(Debug, Clone, Serialize)]
pub struct Contract {
    pub mapping_id: String,
    pub kind: Kind,
    pub source_identity: String,
    pub status: String,
    pub contract_sha256: String,
    pub facets: Facets,
    pub used_by: Vec<String>,
    #[serde(skip)]
    pub title: String,
    #[serde(skip)]
    pub publisher: String,
    #[serde(skip)]
    pub reading: Reading,
    /// The exact record that people approve or reject.
    #[serde(skip)]
    pub original: Value,
}

impl Contract {
    /// Whether the record itself says that nobody may use it.
    pub fn closed(&self) -> bool {
        matches!(self.status.as_str(), "blocked" | "rejected")
    }
}

#[derive(Deserialize)]
struct Line {
    kind: Kind,
    sha256: String,
    title: String,
    publisher: String,
    facets: Facets,
    reading: Reading,
    entry: Value,
}

impl Line {
    fn contract(self) -> Contract {
        let text = |name: &str| self.entry[name].as_str().map(str::to_owned);
        let mapping_id = text("mapping_id").unwrap_or_default();
        let contract_sha256 = digest(&self.entry);
        let status = text("status").or_else(|| text("state")).unwrap_or_else(|| "unstated".into());
        let reading = if contract_sha256 == self.sha256 {
            self.reading
        } else {
            Reading::literal(&self.facets, &status)
        };
        Contract {
            kind: self.kind,
            source_identity: text("source_identity").unwrap_or_default(),
            used_by: reader::users(&mapping_id),
            status,
            mapping_id,
            contract_sha256,
            facets: self.facets,
            title: self.title,
            publisher: self.publisher,
            reading,
            original: self.entry,
        }
    }
}

static ALL: LazyLock<Vec<Contract>> = LazyLock::new(|| {
    let read = |line: &str| match serde_json::from_str::<Line>(line) {
        Ok(line) => Some(line.contract()),
        Err(error) => {
            tracing::error!(%error, "a description of a source cannot be read");
            None
        }
    };
    FILE.lines().filter_map(read).collect()
});

static VERSION: LazyLock<String> = LazyLock::new(|| {
    digest(&all().iter().map(|item| json!([item.kind, item.original])).collect::<Vec<_>>())
});

/// Every description, in a fixed order.
pub fn all() -> &'static [Contract] {
    &ALL
}

pub fn find(mapping: &str) -> Option<&'static Contract> {
    all().iter().find(|contract| contract.mapping_id == mapping)
}

/// Digest of all the descriptions together. It changes when any of them does.
pub fn version() -> &'static str {
    &VERSION
}
