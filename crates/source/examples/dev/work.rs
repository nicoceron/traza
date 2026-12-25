//! Stands in for the slices that read sources and spend units on them.

use std::time::Duration;

use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_cases::{
    Cases, Found, Hook,
    work::{Evidence, EvidenceKind},
};
use traza_kit::{At, Error, Identifier, Result, Str, digest, unchecked};
use traza_source::{
    check,
    usage::{self, Attempt, Ending, Outcome, Refusal, Unit, Workflow},
};
use traza_web::{App, Body, Caller, Json, Out, Path, Response, Routes, redirect_with};

/// Companies of the directory as evidence for a new case.
pub struct Sample;

impl Hook for Sample {
    fn companies<'a>(&'a self, _: &'a App, ids: &'a [Identifier]) -> Found<'a, Vec<Evidence>> {
        Some(Box::pin(async move { ids.iter().map(company).collect() }))
    }
}

fn company(id: &Identifier) -> Result<Evidence> {
    let payload = json!({"name": "Papeles del Llano SAS", "tax_id": "999000101", "sample": true});
    Evidence::new(EvidenceKind::Directory, id, "muestra-1", &payload, true, At::now())
}

pub fn routes() -> Routes {
    Routes::new().page("/muestra/leer/{capability}", read).form("/muestra/consulta", run)
}

/// Reads nothing, but only if the source is open.
async fn read(caller: Caller, Path(id): Path<String>) -> Out<Response> {
    check::read(&caller.app, &id, async { Ok(()) }).await?;
    Ok(redirect_with(format!("/source-operations/{id}"), "La fuente respondió"))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Run {
    /// Names the unit. Repeating it never pays twice.
    unit: Str<3, 200>,
    case_id: Str<1, 160>,
    outcome: Outcome,
    /// How many of [`LISTS`] it asks.
    #[serde(default = "two")]
    lists: usize,
}
unchecked!(Run);

const LISTS: [&str; 9] = [
    "OFAC_SDN",
    "UN_SECURITY_COUNCIL",
    "EU_FINANCIAL_SANCTIONS",
    "WORLD_BANK_DEBARRED",
    "CO_FISCAL_RESPONSIBILITY",
    "CO_SECOP2_FINES",
    "CO_SECOP1_FINES",
    "CO_SIC_FINES",
    "CO_INVIMA_FINES",
];

const fn two() -> usize {
    2
}

#[derive(Serialize)]
struct Ran {
    refusal: Option<Refusal>,
    attempt: Option<Attempt>,
}

/// One verification of a case, from the reservation to its receipt.
async fn run(caller: Caller, Body(run): Body<Run>) -> Out<Json<Ran>> {
    let case = caller.read(|tx| caller.get::<Cases>().get(tx, &run.case_id, None))?;
    let key = digest(&run.unit);
    let unit = Unit {
        workflow: Workflow::Interactive,
        logical_key: &key,
        resource_id: &run.case_id,
        case_id: &run.case_id,
        case_revision: Some(case.revision),
    };
    let until = At::now() + chrono::TimeDelta::minutes(5);
    let refusal = caller.write(|tx| usage::admit(tx, &unit, until))?;
    if refusal.is_some() {
        return Ok(Json(Ran { refusal, attempt: None }));
    }
    tokio::time::sleep(Duration::from_millis(30)).await;
    let ending = Ending {
        outcome: run.outcome,
        // Whoever asks more lists than an attempt has room for leaves the number out.
        source_calls: i64::try_from(run.lists).ok().filter(|asked| *asked <= 2),
        sources: LISTS.iter().take(run.lists).map(|list| (*list).to_owned()).collect(),
        error_code: (run.outcome != Outcome::Completed).then_some("SOURCE_UNAVAILABLE"),
    };
    let attempt = caller.write(|tx| usage::record(tx, &unit, &ending)).map_err(|error| {
        tracing::error!(%error, "the sample run could not be saved");
        Error::internal("sample run")
    })?;
    Ok(Json(Ran { refusal: None, attempt: Some(attempt) }))
}
