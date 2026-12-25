//! What this installation can show now, what it cannot, and why.

use std::collections::BTreeMap;

use serde::Serialize;
use serde_json::Value;
use traza_kit::{At, Result};
use traza_web::App;

use crate::{
    layers::{Ask, CITIES, City, LAYERS, Layer, Reading, Theme, pairs},
    manifest::{CityRecord, FieldRecord, Join, Publication, Quality, TileRecord},
    service::{Geo, Standing},
    store::Edition,
};

#[derive(Debug, Serialize)]
pub struct Catalog {
    pub cities: Vec<CityRecord>,
    pub layers: Vec<Summary>,
    pub unavailable: Vec<Unavailable>,
}

/// A layer that answers, with everything needed to draw it, filter it and understand it.
#[derive(Debug, Serialize)]
pub struct Summary {
    pub layer_id: String,
    pub revision_id: String,
    pub city_id: String,
    pub theme: Theme,
    pub analytics: Reading,
    pub title: String,
    pub description: String,
    pub geometry_kind: String,
    pub source: Publication,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub table_join: Option<Join>,
    pub retrieved_to: At,
    pub row_count: u64,
    pub bounds: Option<[f64; 4]>,
    pub tiles: TileRecord,
    pub fields: Vec<FieldRecord>,
    pub quality: Quality,
    pub method_notes: Vec<String>,
    pub filters: Vec<Condition>,
    pub map_field: &'static str,
    pub map_breaks: Vec<f64>,
}

/// A way to keep only part of the features.
#[derive(Debug, Serialize)]
pub struct Condition {
    pub name: &'static str,
    pub label: &'static str,
    pub kind: &'static str,
    pub minimum: Option<f64>,
    pub maximum: Option<f64>,
    pub options: Value,
    pub default: Option<String>,
}

/// A layer that was loaded and does not answer now. The others keep working.
#[derive(Debug, Serialize)]
pub struct Unavailable {
    pub layer_id: String,
    pub city_id: String,
    pub title: String,
    pub code: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub customer_message: Option<String>,
}

/// Every layer that was ever loaded here, and the cities they are about.
pub fn catalog(app: &App) -> Result<Catalog> {
    let geo = app.get::<Geo>();
    let mut catalog = Catalog { cities: Vec::new(), layers: Vec::new(), unavailable: Vec::new() };
    let mut listed: BTreeMap<&str, &City> = BTreeMap::new();
    for layer in LAYERS.iter() {
        match geo.standing(app, layer)? {
            Standing::Absent => continue,
            Standing::Ready(edition) => catalog.layers.push(summary(&edition)),
            Standing::Down { code, message, paused } => catalog.unavailable.push(Unavailable {
                layer_id: layer.id.clone(),
                city_id: layer.city.id.into(),
                title: layer.title.clone(),
                code,
                customer_message: paused.then_some(message),
            }),
        }
        listed.insert(layer.city.id, layer.city);
    }
    let known = CITIES.iter().filter(|city| listed.contains_key(city.id));
    catalog.cities = known.map(CityRecord::from).collect();
    Ok(catalog)
}

fn summary(edition: &Edition) -> Summary {
    let (layer, record) = (edition.layer, &edition.manifest);
    Summary {
        layer_id: record.layer_id.clone(),
        revision_id: record.revision_id.clone(),
        city_id: layer.city.id.into(),
        theme: record.theme,
        analytics: record.analytics,
        title: record.title.clone(),
        description: record.description.clone(),
        geometry_kind: record.geometry_kind.clone(),
        source: record.source.clone(),
        table_join: record.table_join.clone(),
        retrieved_to: record.acquisition.retrieved_to,
        row_count: record.features.row_count,
        bounds: record.features.bounds,
        tiles: record.tiles.clone(),
        fields: record.fields.clone(),
        quality: record.quality.clone(),
        method_notes: record.method_notes.clone(),
        filters: conditions(layer),
        map_field: layer.map_field,
        map_breaks: layer.breaks.iter().map(|limit| *limit as f64).collect(),
    }
}

fn conditions(layer: &Layer) -> Vec<Condition> {
    let filters = layer.filters().into_iter();
    filters
        .map(|filter| {
            let (kind, range, options) = match filter.ask {
                Ask::Range(low, high) => ("range", Some((low as f64, high as f64)), Value::Null),
                Ask::Set(categories) => ("set", None, pairs(categories)),
            };
            Condition {
                name: filter.name,
                label: filter.label,
                kind,
                minimum: range.map(|(low, _)| low),
                maximum: range.map(|(_, high)| high),
                options,
                default: filter.default.map(|(low, high)| format!("{low},{high}")),
            }
        })
        .collect()
}
