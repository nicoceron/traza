//! What publishers say about their own tables, exactly as the national portal lists them and
//! before Traza interprets anything. It is a catalogue: it never contains a row of a table.

use std::collections::HashMap;

use rayon::prelude::*;
use serde::Deserialize;
use traza_kit::{Error, Result};
use traza_territory::places::{Level, named};

use crate::layer::Layer;

/// The tables of datos.gov.co, one per line.
const TABLES: &[u8] = include_bytes!("../data/tables.jsonl.zst");
/// Geographic records and map services, one per line after the texts they share.
const LAYERS: &[u8] = include_bytes!("../data/layers.jsonl.zst");

/// Tables that the portal credits to another office, found by reading their titles and links.
const OFFICES: &str = include_str!("../model/offices.txt");

/// When the catalogues of tables and of maps were read.
pub const TABLES_SEEN: &str = "2026-08-31";
pub const LAYERS_SEEN: &str = "2026-09-01";

/// One published table.
#[derive(Debug, Clone, Deserialize)]
pub struct Table {
    pub id: String,
    pub name: String,
    pub about: String,
    /// The office that publishes it.
    pub publisher: String,
    /// The office the portal credits, when it is another one.
    #[serde(skip)]
    pub credited: Option<String>,
    pub meta: Meta,
    pub category: Option<String>,
    pub tags: Vec<String>,
    pub license: Option<String>,
    pub created: String,
    /// When the rows and the description last changed, according to the portal.
    pub data_at: Option<String>,
    pub meta_at: Option<String>,
    pub rows: i64,
    /// When Traza last saw this description, and the fingerprint of that answer.
    pub seen_at: String,
    pub sha: String,
    pub views: i64,
    pub official: bool,
    pub link: String,
    pub cols: Vec<Column>,
}

/// What the publisher declared about itself and the coverage of the table.
#[derive(Debug, Clone, Default, Deserialize)]
pub struct Meta {
    #[serde(rename = "Nombre-de-la-Entidad")]
    pub office: Option<String>,
    #[serde(rename = "Sector")]
    pub sector: Option<String>,
    #[serde(rename = "Orden")]
    pub order: Option<String>,
    #[serde(rename = "Cobertura-Geográfica")]
    pub coverage: Option<String>,
    #[serde(rename = "Frecuencia-de-Actualización")]
    pub frequency: Option<String>,
    #[serde(rename = "Departamento")]
    pub department: Option<String>,
    #[serde(rename = "Municipio")]
    pub municipality: Option<String>,
    #[serde(rename = "DIVIPOLA-Municipio")]
    pub divipola: Option<String>,
}

impl Meta {
    /// The municipality of the office. The portal drops the zero that begins the codes of
    /// Antioquia and Atlántico, and a few tables only bring the names.
    fn code(&self) -> Option<String> {
        if let Some(code) = self.divipola.as_deref().filter(|code| !code.is_empty()) {
            return Some(format!("{code:0>5}"));
        }
        let department = named(Level::Department, self.department.as_deref()?, None)?;
        let place = self.municipality.as_deref()?;
        named(Level::Municipality, place, Some(department.code)).map(|place| place.code.to_owned())
    }
}

#[derive(Debug, Clone, Deserialize)]
#[serde(from = "Raw")]
pub struct Column {
    /// Name used in queries.
    pub field: String,
    pub name: String,
    pub kind: Kind,
    pub about: String,
    /// Rows with and without a value, when the portal counted them.
    pub filled: Option<i64>,
    pub empty: Option<i64>,
}

#[derive(Deserialize)]
struct Raw(String, String, Kind, String, Option<i64>, Option<i64>);

impl From<Raw> for Column {
    fn from(Raw(field, name, kind, about, filled, empty): Raw) -> Self {
        Self { field, name, kind, about, filled, empty }
    }
}

/// Types the portal publishes.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Deserialize)]
pub enum Kind {
    Text,
    Number,
    #[serde(rename = "Calendar date", alias = "Date")]
    Date,
    #[serde(rename = "URL", alias = "Document")]
    Link,
    Checkbox,
    Point,
    #[serde(rename = "MultiPolygon", alias = "Polygon", alias = "MultiLine", alias = "Line")]
    Shape,
}

impl Kind {
    pub fn label(self) -> &'static str {
        match self {
            Self::Text => "Texto",
            Self::Number => "Número",
            Self::Date => "Fecha",
            Self::Link => "Enlace",
            Self::Checkbox => "Casilla",
            Self::Point => "Punto",
            Self::Shape => "Forma",
        }
    }
}

/// Every table of the embedded catalogue.
pub fn tables() -> Result<Vec<Table>> {
    let offices = offices();
    unpack(TABLES)?
        .par_lines()
        .map(|line| {
            let mut table: Table = parse(line)?;
            table.meta.divipola = table.meta.code();
            // The first name is whatever someone typed: a person, an area, "no".
            if let Some(office) = table.meta.office.take() {
                table.publisher = office;
            }
            if let Some((office, place)) = offices.get(table.id.as_str()) {
                table.credited = Some(std::mem::replace(&mut table.publisher, (*office).into()));
                table.meta.divipola = (!place.is_empty()).then(|| (*place).to_owned());
                let coverage = if place.is_empty() { "Nacional" } else { "Municipal" };
                table.meta.coverage = Some(coverage.to_owned());
            }
            Ok(table)
        })
        .collect()
}

/// Office and place of each table credited to another one.
fn offices() -> HashMap<&'static str, (&'static str, &'static str)> {
    let mut offices = HashMap::new();
    for line in OFFICES.lines().filter(|line| !line.is_empty() && !line.starts_with('#')) {
        let mut cells = line.split('|').map(str::trim);
        let (office, place) = (cells.next().unwrap_or_default(), cells.next().unwrap_or_default());
        for table in cells.next().unwrap_or_default().split_whitespace() {
            offices.insert(table, (office, place));
        }
    }
    offices
}

/// Every layer of the embedded catalogue and the texts that limit the use of some.
pub fn layers() -> Result<(Vec<Layer>, Vec<String>)> {
    #[derive(Deserialize)]
    struct Shared {
        limits: Vec<String>,
    }
    let text = unpack(LAYERS)?;
    let (shared, layers) = text.split_once('\n').ok_or_else(broken)?;
    let shared: Shared = parse(shared)?;
    Ok((layers.par_lines().map(parse).collect::<Result<_>>()?, shared.limits))
}

fn unpack(packed: &[u8]) -> Result<String> {
    let bytes = zstd::decode_all(packed).map_err(|_| broken())?;
    String::from_utf8(bytes).map_err(|_| broken())
}

fn parse<T: for<'de> Deserialize<'de>>(line: &str) -> Result<T> {
    serde_json::from_str(line).map_err(|_| broken())
}

fn broken() -> Error {
    Error::integrity("CATALOG_INVALID", "El catálogo de fuentes está dañado.")
}
