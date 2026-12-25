//! The common model for programs: what every source is, how far its columns have been read and
//! what would come next.

use std::{collections::BTreeMap, sync::LazyLock};

use serde::Deserialize;
use serde_json::{Value, json};
use traza_kit::{Error, Limit, Str, sha256, text::fold, unchecked};
use traza_web::{Caller, Json, Out, Query};

use super::body;
use crate::{
    asset::{self, ASSETS, Asset, SOURCES},
    atlas::{At, Atlas, Entry, atlas, keys},
    column::Sure,
    hub::HUBS,
    model::model,
    plan::Plan,
    table::Mapped,
};

/// How far the common model has gone with a source.
fn workflow(atlas: &Atlas, entry: &Entry) -> &'static str {
    match entry.at {
        At::Table(at) if checked(atlas, at) => "executable_projection",
        At::Table(_) => "needs_review",
        At::Layer(_) | At::Portal(_) => "not_profiled",
    }
}

/// Whether every column was read beside what its publisher explains.
fn checked(atlas: &Atlas, table: usize) -> bool {
    let columns = &atlas.readings[table].columns;
    !columns.is_empty() && columns.iter().all(|column| column.sure == Sure::Checked)
}

/// Changes when the catalogue or the model do.
static VERSION: LazyLock<String> = LazyLock::new(|| {
    let Ok(atlas) = atlas() else { return String::new() };
    let mut text = String::new();
    for (asset, entry) in ASSETS.iter() {
        text.push_str(&asset.id);
        text.push_str(&body(atlas, entry));
        text.push_str(entry.record.map_or("-", |record| record.id));
    }
    for reading in &atlas.readings {
        reading.columns.iter().for_each(|column| text.push_str(&column.target));
    }
    sha256(text)
});

pub async fn summary(caller: Caller) -> Out<Json<Value>> {
    caller.require("entity:read")?;
    let atlas = atlas()?;
    let mut workflows: BTreeMap<&str, usize> = BTreeMap::new();
    let mut systems: BTreeMap<&str, usize> = BTreeMap::new();
    for (asset, entry) in ASSETS.iter() {
        *workflows.entry(workflow(atlas, entry)).or_default() += 1;
        *systems.entry(asset.system).or_default() += 1;
    }
    let sure = |sure: Sure| {
        atlas.readings.iter().flat_map(|r| &r.columns).filter(|c| c.sure == sure).count()
    };
    let concepts: Vec<Value> = model()
        .things
        .iter()
        .map(|thing| json!({"id": thing.id, "meaning": thing.label, "key": thing.hub}))
        .collect();
    let mappings: Vec<Value> = (0..atlas.tables.len())
        .filter(|at| checked(atlas, *at))
        .map(|at| mapping(atlas, at))
        .collect();
    Ok(Json(json!({
        "version": "atlas/1",
        "records": ASSETS.len(),
        "artifact_sha256": &*VERSION,
        "inspection_statuses": {
            "historical_sample_profile": atlas.tables.len(),
            "not_profiled": ASSETS.len() - atlas.tables.len(),
        },
        "workflow_statuses": workflows,
        "source_systems": systems,
        "columns": {"checked": sure(Sure::Checked), "rule": sure(Sure::Rule),
            "likely": sure(Sure::Likely), "literal": sure(Sure::Literal)},
        "raw_rows_retained": false,
        "fresh_endpoint_audit": false,
        "historical_candidates_auto_promoted": false,
        "ontology": {
            "version": "atlas/1",
            "concepts": concepts,
            "mappings": mappings,
            "source_extensions": [],
            "relationships": HUBS.iter().map(|hub| json!({
                "id": hub.id, "meaning": hub.label, "shares": hub.shares, "national": hub.national,
                "tables": atlas.with_key(hub.id).len(),
            })).collect::<Vec<_>>(),
            "unresolved": [],
            "source_semantic_contracts": [],
        },
        "source_foundation": {"available": false, "first_layer_complete": false},
        "resource_index_available": true,
    })))
}

/// A table whose columns were all checked, with the rule of each one.
fn mapping(atlas: &Atlas, at: usize) -> Value {
    let (table, reading) = (&atlas.tables[at], &atlas.readings[at]);
    let fields = table.cols.iter().zip(&reading.columns).map(|(col, to)| {
        json!({"source": col.field, "target": to.target, "type": to.convert,
            "rule": to.convert, "unit": to.unit})
    });
    json!({
        "mapping_id": format!("atlas-{}/1", table.id),
        "source_identity": format!("www.datos.gov.co:{}", table.id),
        "state": "reviewed_projection",
        "grain": reading.record.map(|record| record.row),
        "fields": fields.collect::<Vec<_>>(),
        "join_policy": "Only equal keys. Names never decide that two records are the same.",
    })
}

fn invalid() -> Error {
    Error::policy("ONTOLOGY_QUERY_INVALID", "Revisa el filtro y la página que pides.")
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Datasets {
    #[serde(default)]
    query: Str<0, 160>,
    status: Option<String>,
    #[serde(default)]
    offset: usize,
    #[serde(default)]
    limit: Limit<25, 100>,
}
unchecked!(Datasets);

pub async fn datasets(caller: Caller, Query(ask): Query<Datasets>) -> Out<Json<Value>> {
    caller.require("entity:read")?;
    let atlas = atlas()?;
    let status = ask.status.as_deref().unwrap_or("all");
    let known = ["all", "not_profiled", "needs_review", "executable_projection"];
    if !known.contains(&status) || ask.offset > 100_000 {
        return Err(invalid().into());
    }
    let words = fold(&ask.query);
    let found: Vec<_> = sources(&words)
        .filter(|(_, _, entry)| status == "all" || workflow(atlas, entry) == status)
        .collect();
    let items: Vec<Value> = found
        .iter()
        .skip(ask.offset)
        .take(*ask.limit)
        .map(|(source, asset, entry)| dataset(atlas, source, asset, entry))
        .collect();
    let next = ask.offset + items.len();
    Ok(Json(json!({
        "items": items,
        "total": found.len(),
        "next_offset": (next < found.len()).then_some(next),
        "version": &*VERSION,
        "review_required": true,
    })))
}

/// Sources whose name or number has the words, in the order of their name.
fn sources(words: &str) -> impl Iterator<Item = (&'static str, &'static Asset, &'static Entry)> {
    SOURCES.iter().filter_map(move |(source, at)| {
        let (asset, entry) = &ASSETS[*at];
        let has = source.contains(words) || fold(&entry.title).contains(words);
        has.then_some((source.as_str(), asset, *entry))
    })
}

fn dataset(atlas: &Atlas, source: &str, asset: &Asset, entry: &Entry) -> Value {
    let workflow = workflow(atlas, entry);
    let (columns, candidates, joins) = match entry.at {
        At::Table(at) => {
            let reading = &atlas.readings[at];
            let read = reading.columns.iter().filter(|column| column.says.is_some()).count();
            (reading.columns.len(), read, keys(reading).len())
        }
        At::Layer(_) | At::Portal(_) => (0, 0, 0),
    };
    let mapped = (workflow == "executable_projection").then(|| format!("atlas-{}/1", entry.id));
    json!({
        "source_identity": source,
        "source_system_id": asset.system,
        "external_id": asset.number,
        "title_untrusted": entry.title,
        "inspection_status": if columns > 0 { "historical_sample_profile" } else { "not_profiled" },
        "historical_evidence_status": (columns > 0).then_some("complete"),
        "workflow_status": workflow,
        "record": entry.record.map(|record| record.id),
        "observed_fields": columns,
        "semantic_candidates": candidates,
        "proposed_joins": joins,
        "mapping_ids": mapped.into_iter().collect::<Vec<_>>(),
        "historical_candidates_auto_usable": false,
        "review_required": true,
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Resources {
    #[serde(default)]
    query: Str<0, 160>,
    kind: Option<Str<1, 100>>,
    access_status: Option<Str<1, 100>>,
    #[serde(default)]
    offset: usize,
    #[serde(default)]
    limit: Limit<25, 100>,
}
unchecked!(Resources);

/// Nothing was asked to the sources themselves, so all of them are only declared.
const ACCESS: &str = "declared_only";

pub async fn resources(caller: Caller, Query(ask): Query<Resources>) -> Out<Json<Value>> {
    caller.require("entity:read")?;
    let atlas = atlas()?;
    let mut kinds: Vec<&str> = asset::kinds().into_keys().collect();
    kinds.sort_unstable();
    let kind = ask.kind.as_deref().unwrap_or("all");
    let access = ask.access_status.as_deref().unwrap_or("all");
    let open = matches!(access, "all" | ACCESS);
    if !(kind == "all" || kinds.contains(&kind)) || !open || ask.offset > 1_000_000 {
        return Err(invalid().into());
    }
    let words = fold(&ask.query);
    let found: Vec<_> =
        sources(&words).filter(|(_, asset, _)| kind == "all" || asset.kind == kind).collect();
    let items: Vec<Value> = found
        .iter()
        .skip(ask.offset)
        .take(*ask.limit)
        .map(|(source, asset, entry)| resource(atlas, source, asset, entry))
        .collect();
    let next = ask.offset + items.len();
    Ok(Json(json!({
        "items": items,
        "total": found.len(),
        "next_offset": (next < found.len()).then_some(next),
        "version": &*VERSION,
        "filters": {"kinds": kinds, "access_statuses": [ACCESS]},
        "semantic_approval_from_accounting": false,
    })))
}

fn resource(atlas: &Atlas, source: &str, asset: &Asset, entry: &Entry) -> Value {
    let none: &[Mapped] = &[];
    let (columns, plan, ways) = match entry.at {
        At::Table(at) => (atlas.readings[at].columns.as_slice(), Some(&atlas.plans[at]), 1),
        At::Layer(at) => (none, None, atlas.maps[at].ways.len()),
        At::Portal(at) => (none, None, usize::from(atlas.portals[at].direct.is_some())),
    };
    let bound = columns.iter().filter(|column| column.says.is_some()).count();
    let comes = plan.is_some_and(Plan::comes);
    json!({
        "source_identity": source,
        "source_system_id": asset.system,
        "family": asset.system,
        "title_untrusted": entry.title,
        "resource_kind": asset.kind,
        "canonical_locator": asset.url,
        "disposition": if comes { "ready_to_bring" } else { "link_only" },
        "current_inventory_present": true,
        "access_status": ACCESS,
        "declared_endpoint_count": ways,
        "tested_endpoint_count": 0,
        "schema_coverage": {
            "declared_field_count": columns.len(),
            "bound_field_count": bound,
            "profile_evidence_field_count": columns.len(),
            "unknown_field_count": columns.len() - bound,
            "row_count_observation": (entry.rows > 0).then_some(entry.rows),
        },
        "semantic_gaps": if entry.record.is_none() { vec!["CLASS_UNKNOWN"] } else { Vec::new() },
        "existing_projection_ids": [],
        "source_semantic_contracts": [],
        "next_action": {
            "action": if comes { "wait_for_download_permission" } else { "open_at_publisher" },
            "protocol": if asset.system == asset::TABLES { "soda" } else { "https" },
            "reason": "DOWNLOADS_LOCKED",
            "bounded": true,
        },
    })
}
