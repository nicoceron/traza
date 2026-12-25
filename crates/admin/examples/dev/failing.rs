//! Pages, actions and runs that fail on purpose.

use std::fs;

use serde::Deserialize;
use serde_json::json;
use traza_cases::{
    Found, Hook,
    work::{Evidence, EvidenceKind},
};
use traza_kit::{At, Error, Identifier, Result, choice, digest, unchecked};
use traza_net::Lake;
use traza_source::{
    reader::COMPANIES,
    usage::{self, Ending, Outcome, Unit, Workflow},
};
use traza_web::{App, Body, Caller, Form, Json, Out, Page, Query, Response, Routes, redirect_with};

pub fn routes() -> Routes {
    Routes::new()
        .page("/muestra/falla", open)
        .form("/muestra/falla", save)
        .form("/muestra/consulta", run)
        .form("/muestra/dano", damage)
}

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

choice! {
    pub enum How {
        Broken = "interna" => "Traza falla",
        Silent = "fuente" => "La fuente no responde",
        Closed = "pausa" => "La fuente está cerrada",
        Hurried = "prisa" => "Hay demasiadas solicitudes",
    }
}

impl How {
    fn error(self) -> Error {
        match self {
            Self::Broken => Error::internal("a failure made on purpose"),
            Self::Silent => {
                Error::unavailable("SOURCE_UNAVAILABLE", "La fuente oficial no respondió a tiempo.")
            }
            Self::Closed => {
                Error::unavailable("CAPABILITY_QUARANTINED", "Esta fuente está en pausa.")
            }
            Self::Hurried => Error::rate_limited("RATE_LIMITED", "Hiciste muchas solicitudes."),
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    como: How,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Damage {
    /// Whether the damaged copy stays.
    queda: bool,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Run {
    /// Names the unit. Repeating it never pays twice.
    unit: String,
    case_id: String,
    outcome: Outcome,
}
unchecked!(Asked, Damage, Run);

async fn open(_: Caller, Query(asked): Query<Asked>) -> Out<Page> {
    Err(asked.como.error().into())
}

async fn save(_: Caller, Form(_, asked): Form<Asked>) -> Out<Response> {
    Err(asked.como.error().into())
}

/// Leaves the copy of a table as a bad disk does, or takes it away.
async fn damage(caller: Caller, Form(_, form): Form<Damage>) -> Out<Response> {
    let table = COMPANIES.dataset;
    caller.get::<Lake>().drop_table(table)?;
    if form.queda {
        let file = caller.cfg.data.join("lake").join(format!("{table}.sqlite"));
        fs::write(file, "Esto ya no es una tabla.").map_err(Error::from)?;
    }
    Ok(redirect_with("/support", "La copia de ejemplo cambió"))
}

/// One check of the lists of a case that ends as asked. One that fails also answers with its
/// error, and one that some list did not answer leaves no code.
async fn run(caller: Caller, Body(run): Body<Run>) -> Out<Json<Option<usage::Attempt>>> {
    let key = digest(&run.unit);
    let unit = Unit {
        workflow: Workflow::Interactive,
        logical_key: &key,
        resource_id: &run.case_id,
        case_id: &run.case_id,
        case_revision: Some(1),
    };
    let ending = Ending {
        outcome: run.outcome,
        source_calls: Some(2),
        sources: vec!["OFAC_SDN".into()],
        error_code: (run.outcome == Outcome::Failed).then_some("SOURCE_UNAVAILABLE"),
    };
    let until = At::now() + chrono::TimeDelta::minutes(5);
    let attempt = caller.write(|tx| {
        if usage::admit(tx, &unit, until)?.is_some() {
            return Ok(None);
        }
        usage::record(tx, &unit, &ending).map(Some)
    })?;
    if run.outcome == Outcome::Failed {
        return Err(How::Silent.error().into());
    }
    Ok(Json(attempt))
}
