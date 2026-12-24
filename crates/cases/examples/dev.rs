//! `cargo run -p traza-cases --example dev` and open <http://localhost:3910/cases>.
//!
//! Made-up companies, purchases and list answers stand in for the slices that read sources, so
//! every kind of case can be opened and decided.

use serde::Deserialize;
use serde_json::json;
use traza_cases::{
    Cases, Found, Hook,
    buyer::{BuyerScope, Observation, Phase, SaveOpportunity, Snapshot},
    opportunity,
    work::{AtRevision, Evidence, EvidenceKind, Offering},
};
use traza_db::{Actor, Key};
use traza_kit::{At, Identifier, List, Result, Str, digest, unchecked};
use traza_web::{App, Caller, Form, Out, Path, Response, redirect_with};

const COMPANIES: [(&str, &str); 2] =
    [("Papeles del Llano SAS", "900000001"), ("Oficina Clara Ltda", "900000002")];

struct Sample;

impl Hook for Sample {
    fn companies<'a>(&'a self, _: &'a App, ids: &'a [Identifier]) -> Found<'a, Vec<Evidence>> {
        Some(Box::pin(async move { ids.iter().map(company).collect() }))
    }
}

fn candidate(name: &str) -> String {
    format!("company-candidate-{}", digest(&name))
}

fn company(id: &Identifier) -> Result<Evidence> {
    let known = COMPANIES.into_iter().find(|(name, _)| candidate(name) == **id);
    let (name, nit) = known.unwrap_or(COMPANIES[0]);
    let payload = json!({"name": name, "tax_id": nit, "city": "Bogotá D.C.", "sample": true});
    Evidence::new(EvidenceKind::Directory, id, "muestra-1", &payload, true, At::now())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Lists {
    revision: i64,
}
unchecked!(Lists);

/// Answers as if both lists had been read: one without results, one with a similar name.
async fn lists(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Lists>,
) -> Out<Response> {
    let now = At::now();
    let answer = |source: &str, status: &str, candidates: serde_json::Value| {
        let check = json!({"source_id": source, "status": status, "candidates": candidates,
            "evidence": [{"sha256": digest(&source)}]});
        Evidence::new(
            EvidenceKind::Screening,
            source,
            "muestra-1",
            &json!({"check": check}),
            true,
            now,
        )
    };
    let found = vec![
        answer("OFAC_SDN", "no_name_candidate", json!([]))?,
        answer("UN_SECURITY_COUNCIL", "matched", json!([{"name": "Papeles del Llano"}]))?,
    ];
    let body = AtRevision { expected_revision: form.revision };
    caller.write(|tx| caller.get::<Cases>().capture_screening(tx, &case, &body, found, &key))?;
    Ok(redirect_with(format!("/cases/{case}/verificaciones"), "Listas consultadas"))
}

/// Purchases saved from a search, still without analysis.
fn purchase(db: &traza_db::Db) -> Result<()> {
    let row = |id: &str, buyer: &str, what: &str, end: &str| Observation {
        observation_id: Observation::id(Phase::Contracts.dataset(), id),
        source_row_id: id.into(),
        record_id: format!("CO1.PCCNTR.{id}"),
        buyer_name: buyer.into(),
        buyer_identifier: None,
        buyer_department: Some("Cundinamarca".into()),
        buyer_city: Some("Bogotá D.C.".into()),
        description: what.into(),
        classification: Some("V1.14111500".into()),
        source_status: Some("En ejecución".into()),
        reference_date: Some("2026-02-01T00:00:00.000".into()),
        end_date: Some(end.into()),
        source_url: None,
    };
    let rows = vec![
        row(
            "1",
            "Alcaldía de ejemplo",
            "Suministro de papelería y útiles de oficina",
            "2027-02-10T00:00:00.000",
        ),
        row(
            "2",
            "Hospital de ejemplo",
            "Compra de resmas de papel bond",
            "2027-05-31T00:00:00.000",
        ),
    ];
    let snapshot = Snapshot {
        schema_version: "buyer-discovery/1".into(),
        snapshot_id: String::new(),
        scope: BuyerScope {
            stage: Phase::Contracts,
            term: Str::clip("papelería"),
            year: 2026,
            department: None,
            limit: 20,
            order: None,
            window_start: None,
            page: None,
            revision: None,
        },
        dataset_id: Phase::Contracts.dataset().into(),
        source_url: "https://www.datos.gov.co/d/jbjy-vk9h".into(),
        source_revision: "1766500000".into(),
        date_basis: Phase::Contracts.date_basis().into(),
        geography_basis: Phase::Contracts.geography_basis().into(),
        observed_at: At::now().to_string(),
        query_sha256: digest(&"consulta"),
        schema_sha256: digest(&"esquema"),
        projection_sha256: String::new(),
        returned_count: 0,
        truncated: false,
        limitations: vec!["Datos de muestra.".into()],
        rows,
    }
    .seal()?;
    let body = SaveOpportunity {
        snapshot_id: snapshot.snapshot_id.clone(),
        observation_ids: List::new(
            snapshot.rows.iter().map(|r| r.observation_id.clone()).collect(),
        )
        .map_err(traza_kit::Error::internal)?,
        title: Str::clip("Papelería para entidades de Bogotá"),
        offering_kind: Offering::Goods,
        commercial_context: None,
        specification: Str::clip("Resmas de papel bond de 75 gramos"),
        note: Str::default(),
    };
    let actor = Actor::person("usr_local", Some("cpdi-default"), "sample");
    db.write(&actor, |tx| {
        if tx.exists("SELECT 1 FROM cases_opportunity_evidence", [])? {
            return Ok(());
        }
        opportunity::save(tx, &body, &snapshot, &Key::new("muestra-compra").expect("a valid key"))?;
        Ok(())
    })
}

#[tokio::main]
async fn main() -> Result<()> {
    for (name, _) in COMPANIES {
        println!(
            "{name}: http://localhost:3910/cases/nuevo?tipo=relationship&empresa={}",
            candidate(name)
        );
    }
    let routes = traza_cases::routes().form("/cases/{case}/listas", lists);
    traza_access::dev::serve(3910, &[], routes, |app| {
        purchase(&app.db).expect("the sample purchase is valid");
        app.with(Cases::new().hook(Sample))
    })
    .await
}
