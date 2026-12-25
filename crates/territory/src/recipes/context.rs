//! What the DANE publishes about the same department and years, shown beside an answer and never
//! joined with it.

use std::collections::BTreeMap;

use serde::Serialize;
use serde_json::{Value, json};
use traza_kit::digest;

use crate::{
    dane::{GDP, POPULATION, POVERTY},
    places::{Place, Unit},
    profile::{self, Hash, Metric},
};

/// Tables that help to read an answer, in alphabetical order.
const TABLES: [&str; 3] = [GDP, POPULATION, POVERTY];
const LIMITS: [&str; 2] = [
    "Context, not a causal join or a demand score. Source universes remain separate.",
    "Procurement refers to buyer location; RNT years are registration cohorts.",
];

#[derive(Debug, Serialize)]
pub struct Context {
    status: &'static str,
    join_basis: &'static str,
    geography: Unit,
    metrics: Vec<ContextMetric>,
    missing_metrics: Vec<&'static str>,
    missing_periods: BTreeMap<&'static str, Vec<i32>>,
    source_revision_ids: Vec<String>,
    caveats: Vec<&'static str>,
    safe_code: Option<String>,
}

/// The rows of two years, with a digest of their own because they are not the whole table.
#[derive(Debug, Serialize)]
struct ContextMetric {
    #[serde(flatten)]
    metric: Metric,
    source_result_hash: Hash,
    source_query_execution_id: String,
}

pub fn context(place: &Place, year: i32) -> Context {
    let profile = profile::profile(place, None);
    let years = [year - 1, year];
    let mut missing_periods = BTreeMap::new();
    let mut metrics = Vec::new();
    for metric in profile.metrics.into_iter().filter(|m| TABLES.contains(&m.metric_version_id)) {
        let (found, metric) = narrowed(metric, place, years);
        missing_periods.insert(
            metric.metric.metric_version_id,
            years.into_iter().filter(|year| !found.contains(year)).collect::<Vec<_>>(),
        );
        if !found.is_empty() {
            metrics.push(metric);
        }
    }
    for table in TABLES {
        missing_periods.entry(table).or_insert_with(|| years.to_vec());
    }
    let missing_metrics = TABLES
        .into_iter()
        .filter(|id| !metrics.iter().any(|kept| kept.metric.metric_version_id == *id))
        .collect();
    Context {
        status: if metrics.is_empty() {
            "no_matching_periods"
        } else if missing_periods.values().any(|years| !years.is_empty()) {
            "partial_context"
        } else {
            "aligned_context"
        },
        join_basis: "explicit_department_code_and_reference_year",
        geography: profile.geography,
        metrics,
        missing_metrics,
        missing_periods,
        source_revision_ids: profile.source_revision_ids,
        caveats: profile.caveats.into_iter().chain(LIMITS).collect(),
        safe_code: None,
    }
}

/// Keeps the rows of the two years and says which of them exist.
fn narrowed(mut metric: Metric, place: &Place, years: [i32; 2]) -> (Vec<i32>, ContextMetric) {
    let year = |text: &str| {
        let row: Value = serde_json::from_str(text).ok()?;
        row.get("period")?.as_str()?.parse::<i32>().ok()
    };
    metric.rows.retain(|row| year(row.get()).is_some_and(|year| years.contains(&year)));
    let found = metric.rows.iter().filter_map(|row| year(row.get())).collect();
    let hash = digest(&json!({
        "projection_version": "decision-context/1",
        "source_result_hash": metric.result_hash,
        "source_query_execution_id": metric.query_execution_id,
        "metric_version_id": metric.metric_version_id,
        "geography_version_id": crate::places::VERSION,
        "department": place.code,
        "periods": years,
        "rows": metric.rows,
    }));
    let source_query_execution_id = std::mem::replace(
        &mut metric.query_execution_id,
        format!("decision-context-{}", &hash[..32]),
    );
    let source_result_hash = std::mem::replace(&mut metric.result_hash, Hash::new(hash));
    (found, ContextMetric { metric, source_result_hash, source_query_execution_id })
}
