//! The catalogue for programs, with the shapes of the published contract.

mod ontology;

use http::Method;
use serde::Deserialize;
use serde_json::{Map, Value, json};
use traza_kit::{
    At as Instant, Error, Identifier, Limit, Result, Str, cursor_decode, cursor_encode, digest,
    sha256, text::fold, unchecked,
};
use traza_web::{Caller, Json, Out, Path, Query, Routes};

use crate::{
    asset::{self, ASSETS, Asset, SYSTEMS},
    atlas::{At, Atlas, Entry, atlas},
    column::Sure,
    model::Privacy,
    phrase::phrase,
    source::{LAYERS_SEEN, TABLES_SEEN},
    table::Mapped,
};

const GET: Method = Method::GET;

pub fn routes() -> Routes {
    Routes::new()
        .api(GET, "/v1/catalog/assets", "catalog.assets.search", search)
        .api(GET, "/v1/catalog/assets/{asset_id}", "catalog.assets.get", get)
        .api(GET, "/v1/catalog/assets/{asset_id}/revisions", "catalog.assets.revisions", revisions)
        .api(GET, "/v1/catalog/coverage", "catalog.coverage", coverage)
        .api(GET, "/v1/ontology", "ontology.summary", ontology::summary)
        .api(GET, "/v1/ontology/datasets", "ontology.datasets", ontology::datasets)
        .api(GET, "/v1/ontology/resources", "ontology.resources", ontology::resources)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Search {
    query: Str<1, 500>,
    #[serde(default)]
    resource_kinds: Vec<String>,
    #[serde(default)]
    source_system_ids: Vec<String>,
    #[serde(default)]
    access_classes: Vec<String>,
    #[serde(default)]
    statuses: Vec<String>,
    #[serde(default)]
    limit: Limit<20, 100>,
    cursor: Option<String>,
}
unchecked!(Search);

async fn search(caller: Caller, Query(ask): Query<Search>) -> Out<Json<Value>> {
    caller.require("catalog:read")?;
    let scope = digest(&json!([
        &*ask.query,
        ask.resource_kinds,
        ask.source_system_ids,
        ask.access_classes,
        ask.statuses,
        *ask.limit,
    ]));
    let scope = format!("assets:{}", &scope[..16]);
    let after = cursor_decode(ask.cursor.as_deref(), &scope)?;
    let after = after.and_then(|position| position.into_iter().next()).unwrap_or_default();
    let words = fold(&ask.query);
    let any = |list: &[String], value: &str| list.is_empty() || list.iter().any(|v| v == value);
    let found: Vec<&(Asset, &Entry)> = ASSETS
        .iter()
        .filter(|(asset, entry)| {
            any(&ask.resource_kinds, asset.kind)
                && any(&ask.source_system_ids, asset.system)
                && any(&ask.access_classes, asset.access)
                && any(&ask.statuses, "active")
                && (fold(&entry.title).contains(&words) || asset.url.contains(&words))
        })
        .collect();
    let rest: Vec<_> = found.iter().filter(|(asset, _)| asset.id > after).collect();
    let page = &rest[..rest.len().min(*ask.limit)];
    let next = page.last().filter(|_| rest.len() > page.len());
    let items: Vec<Value> = page
        .iter()
        .map(|(asset, entry)| {
            json!({
                "asset_id": asset.id,
                "title": entry.title,
                "resource_kind": asset.kind,
                "source_system_id": asset.system,
                "publisher_name": (!entry.publisher.is_empty()).then_some(&entry.publisher),
                "status": "active",
                "access_class": asset.access,
                "current_revision_id": revision_id(entry),
                "evidence": [],
            })
        })
        .collect();
    Ok(Json(json!({
        "items": items,
        "next_cursor": next.map(|(asset, _)| cursor_encode(&scope, std::slice::from_ref(&asset.id))),
        "total_estimate": found.len(),
    })))
}

const fn yes() -> bool {
    true
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Detail {
    /// The catalogue keeps one reading of each source, so any moment gets the same answer.
    #[serde(rename = "as_of")]
    _as_of: Option<Instant>,
    #[serde(default = "yes")]
    include_schema: bool,
    /// Nobody has measured the rows of a source that was not brought.
    #[serde(default = "yes", rename = "include_quality")]
    _quality: bool,
    #[serde(default = "yes")]
    include_distributions: bool,
}
unchecked!(Detail);

fn known(id: &str) -> Result<&'static (Asset, &'static Entry)> {
    asset::find(id)
        .ok_or_else(|| Error::missing("RESOURCE_NOT_FOUND", "Esa fuente no está en el catálogo."))
}

async fn get(
    caller: Caller,
    Path(id): Path<Identifier>,
    Query(ask): Query<Detail>,
) -> Out<Json<Value>> {
    caller.require("catalog:read")?;
    let atlas = atlas()?;
    let (asset, entry) = known(&id)?;
    let schema = if ask.include_schema { schema(atlas, entry) } else { Vec::new() };
    let ways = if ask.include_distributions { ways(atlas, asset, entry) } else { Vec::new() };
    let class = entry.record.map(|record| {
        json!({
            "field_path": "record",
            "value": {"id": record.id, "label": record.label, "row": record.row,
                "thing": record.thing.id, "topic": record.topic.id},
            "assertion_type": if entry.sure >= Sure::Rule { "DERIVED" } else { "PROPOSED" },
            "confidence": null,
            "evidence": [],
        })
    });
    Ok(Json(json!({
        "asset": {
            "asset_id": asset.id,
            "source_system_id": asset.system,
            "external_id": asset.number,
            "canonical_url": asset.url,
            "resource_kind": asset.kind,
            "title": entry.title,
            "access_class": asset.access,
            "materialization_tier": 0,
            "source_metadata": metadata(atlas, entry),
            "current_revision_id": revision_id(entry),
        },
        "current_revision": revision(atlas, asset, entry),
        "distributions": ways,
        "assertions": class.into_iter().collect::<Vec<_>>(),
        "schema": schema,
        "quality_results": [],
        "evidence": [],
        "warnings": [],
    })))
}

/// The columns with their place in the common model.
fn schema(atlas: &Atlas, entry: &Entry) -> Vec<Value> {
    let At::Table(at) = entry.at else { return Vec::new() };
    let (table, reading) = (&atlas.tables[at], &atlas.readings[at]);
    let subject = reading.record.map(|record| record.thing);
    let row = |column: &Mapped, field: &str, name: &str| {
        let says = phrase(column, subject);
        json!({
            "name": column.target,
            "source_field": field,
            "logical_type": column.convert,
            "nullable": true,
            "description": says.map_or_else(|| name.to_owned(), |says| match says.detail {
                Some(detail) => format!("{}, {}", says.text, detail.to_lowercase()),
                None => says.text,
            }),
            "accepted_values": null,
            "privacy_class": match column.privacy {
                Privacy::Open => "PUBLIC",
                Privacy::Mixed => "COMPANIES_ONLY",
                Privacy::Sensitive => "SENSITIVE",
                Privacy::Personal => "PERSONAL",
            },
        })
    };
    table
        .cols
        .iter()
        .zip(&reading.columns)
        .map(|(col, to)| row(to, &col.field, &col.name))
        .collect()
}

fn ways(atlas: &Atlas, asset: &Asset, entry: &Entry) -> Vec<Value> {
    let way = |index: usize, url: &str, format: Option<&str>, role: &str| {
        json!({
            "distribution_id": format!("{}_{index}", asset.id),
            "url": url,
            "format": format,
            "media_type": null,
            "role": role,
            "access_class": asset.access,
        })
    };
    match entry.at {
        At::Table(at) => {
            let rows = format!("https://www.datos.gov.co/resource/{}.json", atlas.tables[at].id);
            vec![way(0, &asset.url, None, "page"), way(1, &rows, Some("json"), "rows")]
        }
        At::Layer(at) => {
            let ways = atlas.maps[at].ways.iter().filter(|way| way.public).enumerate();
            ways.map(|(index, to)| way(index, &to.href, None, to.by.label())).collect()
        }
        At::Portal(at) => {
            let direct = atlas.portals[at].direct.map(|direct| way(1, direct, None, "rows"));
            std::iter::once(way(0, &asset.url, None, "page")).chain(direct).collect()
        }
    }
}

fn metadata(atlas: &Atlas, entry: &Entry) -> Map<String, Value> {
    let value = match entry.at {
        At::Table(at) => {
            let table = &atlas.tables[at];
            json!({
                "publisher": table.publisher, "credited": table.credited,
                "description": table.about, "category": table.category, "tags": table.tags,
                "license": table.license, "terms": entry.terms.id(), "rows": table.rows,
                "columns": table.cols.len(), "updated_at": table.data_at,
                "metadata_updated_at": table.meta_at, "frequency": table.meta.frequency,
                "place": entry.place.map(|place| place.code),
            })
        }
        At::Layer(at) => {
            let layer = &atlas.layers[at];
            json!({
                "publisher": layer.publisher, "description": layer.about,
                "keywords": layer.themes, "terms": entry.terms.id(),
                "limits": layer.limits(&atlas.limits).collect::<Vec<_>>(),
                "format": layer.format, "crs": layer.crs, "bounds": layer.bounds,
                "frequency": layer.frequency, "scale": atlas.maps[at].scale,
                "year": atlas.maps[at].year, "place": entry.place.map(|place| place.code),
            })
        }
        At::Portal(at) => {
            let portal = &atlas.portals[at];
            json!({
                "publisher": portal.office, "description": portal.about,
                "access": portal.access,
            })
        }
    };
    match value {
        Value::Object(map) => map,
        _ => Map::new(),
    }
}

/// Digest of the description a source had when the catalogue was read.
fn body(atlas: &Atlas, entry: &Entry) -> String {
    match entry.at {
        At::Table(at) => atlas.tables[at].sha.clone(),
        At::Layer(at) => atlas.layers[at].sha.clone(),
        At::Portal(at) => sha256(atlas.portals[at].about),
    }
}

fn revision_id(entry: &Entry) -> Option<String> {
    let atlas = atlas().ok()?;
    Some(format!("rev_{}", &sha256(format!("{}\0{}", entry.id, body(atlas, entry)))[..32]))
}

/// Traza has read the description of the source, not its rows.
fn revision(atlas: &Atlas, asset: &Asset, entry: &Entry) -> Value {
    let (rows, changed, fields) = match entry.at {
        At::Table(at) => {
            let table = &atlas.tables[at];
            let fields: Vec<_> = table.cols.iter().map(|c| (&c.field, c.kind.label())).collect();
            (Some(table.rows), table.data_at.as_deref(), Some(digest(&fields)))
        }
        At::Layer(at) => (None, atlas.layers[at].meta_at.as_deref(), None),
        At::Portal(_) => (None, None, None),
    };
    let hash = |hex: String| json!({"algorithm": "sha256", "hex_digest": hex});
    json!({
        "revision_id": revision_id(entry),
        "asset_id": asset.id,
        "source_updated_at": changed.and_then(moment),
        "retrieved_at": moment(if asset.system == asset::TABLES { TABLES_SEEN } else { LAYERS_SEEN }),
        "body_hash": hash(body(atlas, entry)),
        "schema_hash": fields.map(hash),
        "source_row_count": rows,
        "parsed_row_count": null,
        "checkpoint": null,
        "status": "metadata_only",
    })
}

/// `2026-08-31` or a longer text that starts so, as an instant.
fn moment(text: &str) -> Option<Instant> {
    Instant::parse(text).or_else(|| Instant::parse(&format!("{}T00:00:00Z", text.get(..10)?)))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Revisions {
    #[serde(default, rename = "limit")]
    _limit: Limit<50, 100>,
    cursor: Option<String>,
}
unchecked!(Revisions);

async fn revisions(
    caller: Caller,
    Path(id): Path<Identifier>,
    Query(ask): Query<Revisions>,
) -> Out<Json<Value>> {
    caller.require("catalog:read")?;
    let (asset, entry) = known(&id)?;
    let read = cursor_decode(ask.cursor.as_deref(), &format!("revisions:{}", asset.id))?;
    let items = if read.is_some() { Vec::new() } else { vec![revision(atlas()?, asset, entry)] };
    Ok(Json(json!({"items": items, "next_cursor": null})))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Coverage {
    #[serde(default)]
    source_system_ids: Vec<String>,
    #[serde(default)]
    publisher_ids: Vec<String>,
    #[serde(default)]
    resource_kinds: Vec<String>,
    #[serde(default)]
    statuses: Vec<String>,
    #[serde(default)]
    access_classes: Vec<String>,
    scan_run_id: Option<String>,
}
unchecked!(Coverage);

/// What each reading of a catalogue found and how much of it has a class.
async fn coverage(caller: Caller, Query(ask): Query<Coverage>) -> Out<Json<Value>> {
    caller.require("catalog:read")?;
    let other = [&ask.publisher_ids, &ask.resource_kinds, &ask.statuses, &ask.access_classes];
    if other.iter().any(|list| !list.is_empty()) {
        return Err(Error::policy(
            "COVERAGE_FILTER_UNSUPPORTED",
            "La cobertura solo se puede filtrar por sistema y por lectura.",
        )
        .into());
    }
    let scan = |system: &str| {
        let day = if system == asset::TABLES { TABLES_SEEN } else { LAYERS_SEEN };
        (format!("scan_{}", &sha256(format!("{system}\0{day}"))[..32]), day)
    };
    let systems = SYSTEMS.into_iter().filter(|system| {
        (ask.source_system_ids.is_empty() || ask.source_system_ids.iter().any(|s| s == system))
            && ask.scan_run_id.as_ref().is_none_or(|id| *id == scan(system).0)
    });
    let bucket = |dimensions: Value, entries: &[&Entry]| {
        let classed = entries.iter().filter(|entry| entry.record.is_some()).count();
        json!({
            "dimensions": dimensions,
            "discovered": entries.len(),
            "classified": classed,
            "inaccessible": 0,
            "unresolved": entries.len() - classed,
        })
    };
    let (mut scans, mut buckets, mut whole) = (Vec::new(), Vec::new(), Vec::new());
    for system in systems {
        let entries: Vec<&Entry> =
            ASSETS.iter().filter(|(asset, _)| asset.system == system).map(|(_, e)| *e).collect();
        let (id, day) = scan(system);
        let dimensions = json!({
            "source_system_id": system,
            "scan_run_id": id,
            "scanner_version": "atlas/1",
            "status": "completed",
            "started_at": moment(day),
            "completed_at": moment(day),
            "counters_finalized": "true",
            "terminal_exceptions": "0",
        });
        buckets.push(bucket(dimensions, &entries));
        scans.push(id);
        whole.extend(entries);
    }
    let dimensions = json!({
        "scope": "latest_attempts_with_finalized_counters",
        "finalized_scans": scans.len().to_string(),
        "unfinalized_scans": "0",
    });
    Ok(Json(json!({
        "scan_run_ids": scans,
        "as_of": Instant::now(),
        "totals": bucket(dimensions, &whole),
        "buckets": buckets,
        "warnings": ["COVERAGE_SCAN_COUNTS_NOT_UNIQUE_RESOURCES"],
    })))
}
