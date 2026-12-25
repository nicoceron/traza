//! Reads a complete layer from an ArcGIS map service.
//!
//! Pages follow the identity of the rows, never an offset, so a row that appears or disappears
//! in the middle is noticed. The service has to announce the same structure and the same number
//! of rows before and after, and that number has to be the number of rows that were read.

use std::{
    collections::BTreeSet,
    time::{Duration, Instant},
};

use serde::Deserialize;
use serde_json::{Value, json};
use sha2::{Digest as _, Sha256};
use traza_kit::{At, Error, Result, digest};
use traza_net::{Fetch, Net};
use url::Url;

use super::{
    broken,
    journal::{Observation, Structure},
};
use crate::{builder::Published, layers::Layer, manifest::Acquisition};

const LARGEST_PAGE: usize = 64 * 1024 * 1024;
const LARGEST_DESCRIPTION: usize = 2_000_000;
const SMALLEST_PAGE: u32 = 5;
/// Pause between pages, so the service keeps answering everybody else.
const PAUSE: Duration = Duration::from_millis(500);
/// How long the network lets a failing host rest.
const REST: Duration = Duration::from_secs(61);
const METRES_PER_DEGREE: f64 = 111_320.0;

const GEOMETRIES: [&str; 6] = [
    "esriGeometryPoint",
    "esriGeometryMultipoint",
    "esriGeometryPolyline",
    "esriGeometryPolygon",
    "esriGeometryEnvelope",
    "esriGeometryMultipatch",
];

/// Why a layer could not be read.
pub(super) enum Stop {
    Failed(Error),
    /// The source answered, but it no longer has what the layer needs.
    Changed(Box<Observation>),
}

impl From<Error> for Stop {
    fn from(error: Error) -> Self {
        Self::Failed(error)
    }
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Description {
    id: i64,
    geometry_type: String,
    object_id_field: Option<String>,
    fields: Vec<Column>,
    #[serde(default)]
    max_record_count: u32,
    #[serde(default)]
    advanced_query_capabilities: Capabilities,
}

#[derive(Deserialize)]
struct Column {
    name: String,
    #[serde(rename = "type")]
    kind: String,
}

#[derive(Default, Deserialize)]
#[serde(rename_all = "camelCase")]
struct Capabilities {
    #[serde(default)]
    supports_order_by: bool,
}

pub(super) struct MapService<'a> {
    net: &'a Net,
    layer: &'static Layer,
    address: Url,
    until: Instant,
    page_size: u32,
}

impl<'a> MapService<'a> {
    pub(super) fn new(net: &'a Net, layer: &'static Layer, until: Instant) -> Result<Self> {
        let address = Url::parse(&layer.source.service_url).map_err(Error::internal)?;
        Ok(Self { net, layer, address, until, page_size: layer.source.page_size })
    }

    /// Reads every row in pages and proves that nothing moved meanwhile.
    pub(super) async fn read(
        &mut self,
        mut each: impl FnMut(Vec<Published>) -> Result<()>,
    ) -> Result<Acquisition, Stop> {
        let started = At::now();
        let (structure, id_field) = self.describe().await?;
        let before = self.count().await?;
        let (mut last, mut rows, mut pages, mut receipts) = (-1, 0, 0, Sha256::new());
        loop {
            let (page, receipt) = self.page(&id_field, last).await?;
            let Some(newest) = page.last().and_then(|row| row.id) else { break };
            last = newest;
            rows += page.len() as u64;
            pages += 1;
            receipts.update(receipt);
            each(page)?;
            tokio::time::sleep(PAUSE).await;
        }
        let after = self.count().await?;
        if structure != self.describe().await?.0 || before != after || after != rows {
            return Err(Stop::Failed(broken(
                "GEO_SOURCE_CHANGED",
                "La fuente cambió mientras se leía. Vuelve a cargar la capa.",
            )));
        }
        Ok(Acquisition {
            source_metadata_sha256: structure,
            count_before: before,
            count_after: after,
            pages,
            page_receipts_sha256: hex::encode(receipts.finalize()),
            retrieved_from: started,
            retrieved_to: At::now(),
        })
    }

    /// Digest of the structure of the source and the column that identifies its rows.
    async fn describe(&self) -> Result<(String, String), Stop> {
        let (value, receipt, size) = self.ask("", &[("f", "json")], LARGEST_DESCRIPTION).await?;
        let unreadable =
            || broken("GEO_SOURCE_METADATA", "La fuente no describe esta capa como se esperaba.");
        let about: Description = serde_json::from_value(value).map_err(|_| unreadable())?;
        let names: BTreeSet<&str> = about.fields.iter().map(|field| field.name.as_str()).collect();
        let place = self.address.path_segments().and_then(|mut parts| parts.next_back());
        if place != Some(about.id.to_string().as_str())
            || names.len() != about.fields.len()
            || !GEOMETRIES.contains(&about.geometry_type.as_str())
        {
            return Err(unreadable().into());
        }
        let mut columns: Vec<_> = about.fields.iter().map(|f| (&f.name, &f.kind)).collect();
        columns.sort_unstable();
        let structure = digest(&json!({
            "geometry_type": about.geometry_type,
            "object_id_field": about.object_id_field,
            "fields": columns,
        }));
        let mut ids = about.fields.iter().filter(|field| field.kind == "esriFieldTypeOID");
        let id_field = match (ids.next(), ids.next()) {
            (Some(only), None) => only.name.clone(),
            _ => {
                return Err(Stop::Failed(broken(
                    "GEO_SOURCE_OBJECT_ID_UNKNOWN",
                    "La fuente no dice qué columna identifica cada registro.",
                )));
            }
        };
        let expected = Structure::of(self.layer);
        let missing: Vec<String> = expected
            .required_fields
            .iter()
            .filter(|name| !names.contains(name.as_str()))
            .cloned()
            .collect();
        if !missing.is_empty() || about.geometry_type != expected.geometry_type {
            return Err(Stop::Changed(Box::new(Observation {
                schema_version: "city-geo-source-structure/1".into(),
                run_id: String::new(),
                layer_id: self.layer.id.clone(),
                spec_sha256: self.layer.digest(),
                source_url: self.layer.source.service_url.clone(),
                source_layer_id: about.id,
                expected_schema_sha256: digest(&expected),
                expected,
                observed_schema_sha256: structure,
                observed_geometry: about.geometry_type,
                code: if missing.is_empty() {
                    "GEO_SOURCE_GEOMETRY_CHANGED"
                } else {
                    "GEO_SOURCE_SCHEMA_CHANGED"
                }
                .into(),
                missing_fields: missing,
                response_sha256: receipt,
                response_bytes: size as u64,
                observed_at: At::now(),
            })));
        }
        if about.max_record_count < self.layer.source.page_size {
            return Err(Stop::Failed(broken(
                "GEO_PAGE_SIZE",
                "La fuente ya no entrega páginas del tamaño esperado.",
            )));
        }
        if !about.advanced_query_capabilities.supports_order_by {
            return Err(Stop::Failed(broken(
                "GEO_SOURCE_ORDER_UNSUPPORTED",
                "La fuente ya no entrega los registros en orden.",
            )));
        }
        Ok((structure, id_field))
    }

    async fn count(&self) -> Result<u64> {
        let scope = self.layer.source.scope_filter.as_str();
        let query = [("where", scope), ("returnCountOnly", "true"), ("f", "json")];
        let (value, ..) = self.ask("/query", &query, LARGEST_DESCRIPTION).await?;
        value.get("count").and_then(Value::as_u64).ok_or_else(|| {
            broken("GEO_SOURCE_COUNT", "La fuente no dijo cuántos registros tiene la capa.")
        })
    }

    /// The rows that follow `last`. A page the service cannot deliver is asked again by halves.
    async fn page(&mut self, id_field: &str, last: i64) -> Result<(Vec<Published>, String)> {
        #[derive(Deserialize)]
        struct Page {
            features: Vec<Published>,
        }
        let source = &self.layer.source;
        let scope = format!("({}) AND {id_field} > {last}", source.scope_filter);
        let order = format!("{id_field} ASC");
        let mut columns = vec![id_field.to_owned()];
        columns.extend(self.layer.source_columns());
        let columns = columns.join(",");
        let detail = source.offset_m.map(|offset| format!("{:.9}", offset / METRES_PER_DEGREE));
        let (value, receipt) = loop {
            let size = self.page_size.to_string();
            let mut query = vec![
                ("where", scope.as_str()),
                ("orderByFields", &order),
                ("outFields", &columns),
                ("outSR", "4326"),
                ("geometryPrecision", "7"),
                ("returnGeometry", "true"),
                ("resultRecordCount", &size),
            ];
            query.extend(detail.as_deref().map(|detail| ("maxAllowableOffset", detail)));
            query.push(("f", "geojson"));
            match self.ask("/query", &query, LARGEST_PAGE).await {
                Ok((value, receipt, _)) => break (value, receipt),
                Err(error) if error.is("SOURCE_RESTING") => tokio::time::sleep(REST).await,
                Err(error) if too_heavy(&error) && self.page_size > SMALLEST_PAGE => {
                    self.page_size = (self.page_size / 2).max(SMALLEST_PAGE);
                }
                Err(error) => return Err(error),
            }
        };
        let mut page = serde_json::from_value::<Page>(value)
            .map_err(|_| broken("GEO_SOURCE_PAGE_INVALID", "La fuente entregó una página dañada."))?
            .features;
        let mut newest = last;
        for row in &mut page {
            let id = row.properties.get(id_field).and_then(Value::as_i64).or(row.id);
            match id.filter(|id| *id > newest) {
                Some(id) => newest = id,
                None => {
                    return Err(broken(
                        "GEO_SOURCE_ORDER_VIOLATED",
                        "La fuente repitió o desordenó los registros.",
                    ));
                }
            }
            row.id = Some(newest);
        }
        Ok((page, receipt))
    }

    /// One answer, its digest and its size.
    async fn ask(
        &self,
        path: &str,
        query: &[(&str, &str)],
        most: usize,
    ) -> Result<(Value, String, usize)> {
        if Instant::now() > self.until {
            return Err(Error::unavailable(
                "GEO_DEADLINE",
                "La fuente tardó demasiado en entregar la capa completa.",
            ));
        }
        let mut address = self.address.clone();
        address.set_path(&format!("{}{path}", self.address.path()));
        address.query_pairs_mut().extend_pairs(query);
        let fetch = Fetch::new(address).bulk().max_bytes(most).timeout(120);
        let reply = self.net.get(fetch).await?;
        let value: Value = reply.json()?;
        // These services report many failures inside a successful answer.
        if value.get("error").is_some() {
            return Err(broken("GEO_SOURCE_ERROR", "La fuente respondió con un error."));
        }
        Ok((value, reply.sha256, reply.bytes.len()))
    }
}

/// Failures that a page with fewer rows may avoid.
fn too_heavy(error: &Error) -> bool {
    [
        "GEO_SOURCE_ERROR",
        "SOURCE_FORMAT_CHANGED",
        "SOURCE_INTERRUPTED",
        "SOURCE_TOO_LARGE",
        "SOURCE_UNAVAILABLE",
    ]
    .contains(&error.code())
}
