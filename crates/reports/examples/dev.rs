//! `cargo run -p traza-reports --example dev` and open <http://localhost:3916/lists>.
//!
//! Made-up companies and list answers stand in for the slices that read sources.

use serde::Deserialize;
use serde_json::json;
use traza_cases::{
    Cases, Found, Hook,
    work::{AtRevision, Evidence, EvidenceKind},
};
use traza_kit::{At, Error, Identifier, Result, digest, unchecked};
use traza_web::{App, Caller, Form, Out, Path, Response, redirect_with};

const COMPANIES: [(&str, &str, &str); 5] = [
    ("Papeles del Llano SAS", "999000101", "Bogotá D.C."),
    ("Oficina Clara Ltda", "999000102", "Medellín"),
    ("Suministros Andinos de Muestra SAS", "999000103", "Cali"),
    ("Construcciones Río Claro SAS", "999000104", "Bucaramanga"),
    ("Café Monte Verde SAS", "999000105", "Manizales"),
];

struct Sample;

impl Hook for Sample {
    fn companies<'a>(&'a self, _: &'a App, ids: &'a [Identifier]) -> Found<'a, Vec<Evidence>> {
        Some(Box::pin(async move { ids.iter().map(company).collect() }))
    }

    fn nit<'a>(&'a self, _: &'a App, id: &'a Identifier) -> Found<'a, String> {
        Some(Box::pin(async move { Ok(known(id)?.1.to_owned()) }))
    }
}

fn candidate(name: &str) -> String {
    format!("company-candidate-{}", digest(&name))
}

fn known(id: &Identifier) -> Result<(&'static str, &'static str, &'static str)> {
    let found = COMPANIES.into_iter().find(|(name, ..)| candidate(name) == **id);
    found.ok_or_else(|| Error::missing("COMPANY_NOT_FOUND", "No encontramos esa empresa."))
}

fn company(id: &Identifier) -> Result<Evidence> {
    let (name, nit, city) = known(id)?;
    let payload = json!({"name": name, "tax_id": nit, "city": city, "sample": true});
    Evidence::new(EvidenceKind::Directory, id, "muestra-1", &payload, true, At::now())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Lists {
    revision: i64,
}
unchecked!(Lists);

/// Answers as if both official lists had been read: one without results, one with a similar name.
async fn lists(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Lists>,
) -> Out<Response> {
    let answer = |source: &str, status: &str, candidates: serde_json::Value| {
        let check = json!({"source_id": source, "status": status, "candidates": candidates,
            "evidence": [{"sha256": digest(&source)}]});
        let payload = json!({"check": check});
        Evidence::new(EvidenceKind::Screening, source, "muestra-1", &payload, true, At::now())
    };
    let found = vec![
        answer("OFAC_SDN", "no_name_candidate", json!([]))?,
        answer("UN_SECURITY_COUNCIL", "matched", json!([{"name": "Papeles del Llano"}]))?,
    ];
    let body = AtRevision { expected_revision: form.revision };
    caller.write(|tx| caller.get::<Cases>().capture_screening(tx, &case, &body, found, &key))?;
    Ok(redirect_with(format!("/cases/{case}/verificaciones"), "Listas consultadas"))
}

#[tokio::main]
async fn main() -> Result<()> {
    for (name, ..) in COMPANIES {
        let id = candidate(name);
        println!("{name}: http://localhost:3916/cases/nuevo?tipo=relationship&empresa={id}");
    }
    let routes =
        traza_cases::routes().form("/cases/{case}/listas", lists).merge(traza_reports::routes());
    traza_access::dev::serve(3916, &[], routes, |app| {
        traza_reports::install(app.with(Cases::new().hook(Sample).hook(traza_reports::Hooks)))
    })
    .await
}
