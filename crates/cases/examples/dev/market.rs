//! Made-up companies, list answers and purchases, served by the same operations as the real ones.

use std::{
    collections::HashMap,
    sync::{
        Mutex,
        atomic::{AtomicU32, Ordering},
    },
};

use chrono::{Datelike, NaiveDate, TimeDelta};
use http::Method;
use serde::Deserialize;
use serde_json::{Value, json};
use traza_cases::{
    Cases,
    buyer::{
        BuyerScope, Channel, Observation, OpportunityEvidence, Order, Phase, SaveOpportunity,
        Snapshot,
    },
    opportunity,
    renewal::{ContractIdentity, DATASET, Revalidation, SourceAnswer},
    work::{AtRevision, Evidence, EvidenceKind, Offering},
};
use traza_db::{Actor, Db, Key};
use traza_kit::{
    At, Digest, Error, Identifier, List, Result, Str, digest, text::fold, time, unchecked,
};
use traza_web::{
    Body, Caller, Created, Form, Json, Key as RequestKey, Out, Path, Query, Response, Routes,
    redirect_with,
};

pub const DIRECTORY: &str = "www.datos.gov.co:c82u-588k";
const REVISION: &str = "muestra-1";
const PUBLISHED: &str = "2026-12-01T13:00:00Z";

pub struct Company {
    pub name: &'static str,
    pub nit: &'static str,
    pub city: &'static str,
    pub activity: &'static str,
}

const fn known(
    name: &'static str,
    nit: &'static str,
    city: &'static str,
    activity: &'static str,
) -> Company {
    Company { name, nit, city, activity }
}

pub const COMPANIES: [Company; 6] = [
    known("Papeles del Llano SAS", "999000101", "Bogotá D.C.", "4761"),
    known("Oficina Clara Ltda", "999000102", "Medellín", "4669"),
    known("Suministros Andinos de Muestra SAS", "999000103", "Cali", "4690"),
    known("Construcciones Río Claro SAS", "999000104", "Bucaramanga", "4290"),
    known("Café Monte Verde SAS", "999000105", "Manizales", "1061"),
    // The first company again, under the name it had before.
    known("Papelería Llanos y Cía Ltda", "999000101", "Villavicencio", "4761"),
];

/// This company moves every time someone reads its record, to try what a change reopens.
const RESTLESS: &str = "999000104";
static READINGS: AtomicU32 = AtomicU32::new(1);

impl Company {
    pub fn id(&self) -> String {
        format!("company-candidate-{}", digest(&(DIRECTORY, self.nit, self.name)))
    }

    fn candidate(&self) -> Value {
        let named = COMPANIES.iter().filter(|other| other.nit == self.nit).count();
        json!({
            "candidate_id": self.id(),
            "name": self.name,
            "identifier_masked": format!("******{}", &self.nit[6..]),
            "identifier_scheme": "NIT_CO_BASE",
            "check_digit_status": "source_declared_checksum_valid",
            "source_ids": [DIRECTORY],
            "evidence_page_sha256": [digest(&REVISION)],
            "literal_name_conflict": named > 1,
            "identity_status": "source_observation_not_canonical",
        })
    }

    /// What a case keeps about this company.
    pub fn evidence(&self) -> Result<Evidence> {
        let mut payload = self.candidate();
        let mut revision = REVISION.to_owned();
        if self.nit == RESTLESS {
            let reading = READINGS.fetch_add(1, Ordering::Relaxed);
            revision = format!("muestra-{reading}");
            payload["address"] = format!("Calle {reading} # 10-20").into();
        }
        payload["revision_id"] = revision.as_str().into();
        payload["tax_id"] = self.nit.into();
        payload["city"] = self.city.into();
        payload["activity"] = self.activity.into();
        let published = At::parse(PUBLISHED).ok_or_else(|| Error::internal("sample date"))?;
        Evidence::new(EvidenceKind::Directory, &self.id(), &revision, &payload, true, published)
    }

    pub fn matching(words: &str) -> impl Iterator<Item = &'static Self> {
        let words = fold(words);
        COMPANIES
            .iter()
            .filter(move |company| fold(company.name).contains(&words) || company.nit == words)
    }
}

pub fn companies(ids: &[Identifier]) -> Result<Vec<Evidence>> {
    let one = |id: &Identifier| {
        let found = COMPANIES.iter().find(|company| company.id() == **id);
        found.map_or_else(
            || Err(Error::missing("COMPANY_NOT_FOUND", "Esa empresa no está en el directorio.")),
            Company::evidence,
        )
    };
    ids.iter().map(one).collect()
}

/// Searches already answered, so what a person picks is what they saw.
#[derive(Default)]
pub struct Answers(Mutex<HashMap<String, Snapshot>>);

impl Answers {
    fn keep(&self, snapshot: &Snapshot) {
        let mut answers = self.0.lock().expect("no search panics");
        answers.insert(snapshot.snapshot_id.clone(), snapshot.clone());
    }

    fn get(&self, id: &str) -> Result<Snapshot> {
        self.0.lock().expect("no search panics").get(id).cloned().ok_or_else(|| {
            Error::missing("BUYER_SNAPSHOT_NOT_FOUND", "Esa búsqueda ya no está. Hazla de nuevo.")
        })
    }
}

pub fn routes() -> Routes {
    Routes::new()
        .api(Method::GET, "/v1/organizations/discover", "organizations.discover", discover)
        .api(Method::GET, "/v1/buyer-discovery", "buyers.discover", purchases)
        .api(Method::POST, "/v1/cases/from-opportunity", "cases.opportunity.create", start)
        .form("/cases/{case}/listas", lists)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Wanted {
    query: Str<3, 120>,
    limit: Option<usize>,
}

async fn discover(caller: Caller, Query(wanted): Query<Wanted>) -> Out<Json<Value>> {
    caller.require("entity:read")?;
    let mut found: Vec<_> = Company::matching(&wanted.query).map(Company::candidate).collect();
    let limit = wanted.limit.unwrap_or(20);
    let truncated = found.len() > limit;
    found.truncate(limit);
    Ok(Json(json!({"candidates": found, "truncated": truncated})))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Purchases {
    stage: Phase,
    term: Str<3, 80>,
    year: i32,
    department: Option<Str<2, 2>>,
    limit: Option<u8>,
    order: Option<Order>,
    window_start: Option<NaiveDate>,
    #[serde(rename = "buyer_channel")]
    _channel: Option<Channel>,
}
unchecked!(Wanted, Purchases, Lists);

async fn purchases(caller: Caller, Query(wanted): Query<Purchases>) -> Out<Json<Value>> {
    caller.require("catalog:read")?;
    let scope = BuyerScope {
        stage: wanted.stage,
        term: wanted.term,
        year: wanted.year,
        department: wanted.department,
        limit: wanted.limit.unwrap_or(20),
        order: wanted.order,
        window_start: wanted.window_start,
        page: None,
        revision: None,
    };
    let snapshot = search(scope)?;
    caller.get::<Answers>().keep(&snapshot);
    Ok(Json(json!({"cache_state": "fetched", "snapshot": snapshot})))
}

async fn start(
    caller: Caller,
    RequestKey(key): RequestKey,
    Body(body): Body<SaveOpportunity>,
) -> Out<Created<OpportunityEvidence>> {
    let snapshot = caller.get::<Answers>().get(&body.snapshot_id)?;
    Ok(Created(caller.write(|tx| opportunity::save(tx, &body, &snapshot, &key))?))
}

/// Contracts that end soon, later, already ended and without a published date.
fn contracts() -> Vec<Observation> {
    let day = |days: i64| Some(format!("{}T00:00:00.000", time::today() + TimeDelta::days(days)));
    let row = |id: &str, buyer: (&str, &str, &str), what: &str, signed: i64, end: Option<i64>| {
        Observation {
            observation_id: Observation::id(DATASET, id),
            source_row_id: id.into(),
            record_id: format!("CO1.PCCNTR.{id}"),
            buyer_name: buyer.0.into(),
            buyer_identifier: Some(buyer.1.into()),
            buyer_department: Some(buyer.2.into()),
            buyer_city: None,
            description: what.into(),
            classification: Some("V1.14111500".into()),
            source_status: Some("En ejecución".into()),
            reference_date: day(signed),
            end_date: end.and_then(day),
            source_url: None,
        }
    };
    vec![
        row(
            "9001",
            ("Alcaldía de Ejemplo", "999000201", "Cundinamarca"),
            "Suministro de papelería y útiles de oficina, con papel bond carta de 75 gramos",
            -200,
            Some(60),
        ),
        row(
            "9002",
            ("Hospital San Ejemplo ESE", "999000202", "Antioquia"),
            "Compra de resmas de papel bond para las áreas administrativas",
            -100,
            Some(400),
        ),
        row(
            "9003",
            ("Gobernación de Muestra", "999000203", "Santander"),
            "Suministro de papel y tintas para impresoras",
            -400,
            Some(-20),
        ),
        row(
            "9004",
            ("Institución Educativa La Muestra", "999000204", "Caldas"),
            "Dotación de papel y material escolar",
            -30,
            None,
        ),
    ]
}

fn search(scope: BuyerScope) -> Result<Snapshot> {
    let words = fold(&scope.term);
    let rows = contracts().into_iter().filter(|row| fold(&row.description).contains(&words));
    Snapshot {
        schema_version: "buyer-discovery/1".into(),
        snapshot_id: String::new(),
        dataset_id: scope.stage.dataset().into(),
        source_url: format!("https://www.datos.gov.co/d/{}", scope.stage.dataset()),
        source_revision: "1766500000".into(),
        date_basis: scope.stage.date_basis().into(),
        geography_basis: scope.stage.geography_basis().into(),
        observed_at: At::now().to_string(),
        query_sha256: digest(&scope),
        schema_sha256: digest(&"esquema"),
        projection_sha256: String::new(),
        returned_count: 0,
        truncated: false,
        limitations: vec!["Datos de muestra.".into()],
        rows: rows.take(scope.limit.into()).collect(),
        scope,
    }
    .seal()
}

/// Purchases saved from a search, still without analysis.
pub fn saved_purchase(db: &Db) -> Result<()> {
    let snapshot = search(BuyerScope {
        stage: Phase::Contracts,
        term: Str::clip("papel"),
        year: time::today().year(),
        department: None,
        limit: 2,
        order: None,
        window_start: None,
        page: None,
        revision: None,
    })?;
    let chosen = snapshot.rows.iter().map(|row| row.observation_id.clone()).collect();
    let body = SaveOpportunity {
        snapshot_id: snapshot.snapshot_id.clone(),
        observation_ids: List::new(chosen).map_err(Error::internal)?,
        title: Str::clip("Papel para entidades de Cundinamarca"),
        offering_kind: Offering::Goods,
        commercial_context: None,
        specification: Str::clip("Resmas de papel bond de 75 gramos"),
        note: Str::default(),
    };
    db.write(&Actor::person("usr_local", Some("cpdi-default"), "sample"), |tx| {
        if tx.exists("SELECT 1 FROM cases_opportunity_evidence", [])? {
            return Ok(());
        }
        opportunity::save(tx, &body, &snapshot, &Key::new("muestra-compra")?)?;
        Ok(())
    })
}

/// The contract as the source publishes it now. Every reading leaves its own proof.
pub fn contract(identity: &ContractIdentity) -> Result<Revalidation> {
    let row = contracts()
        .into_iter()
        .find(|row| row.source_row_id == identity.source_row_id)
        .ok_or_else(|| Error::missing("CONTRACT_NOT_FOUND", "La fuente ya no lo publica."))?;
    let hash = |value: &str| Digest::new(digest(&value)).map_err(Error::internal);
    let now = At::now();
    let answer = |what: &str| -> Result<SourceAnswer> {
        Ok(SourceAnswer {
            url: format!("https://www.datos.gov.co/{what}/{DATASET}.json"),
            status: 200,
            retrieved_at: now.to_string(),
            body_sha256: hash(what)?,
            size_bytes: 1024,
        })
    };
    Revalidation {
        schema_version: "contract-revalidation/1".into(),
        proof_id: String::new(),
        dataset_id: DATASET.into(),
        identity: identity.clone(),
        row_sha256: Digest::new(digest(&row)).map_err(Error::internal)?,
        row,
        source_updated_at: "2026-12-01T00:00:00.000000Z".into(),
        source_revision: "1766500000".into(),
        schema_sha256: hash("esquema")?,
        query_sha256: hash("consulta")?,
        responses: vec![answer("views")?, answer("resource")?, answer("views")?],
    }
    .seal()
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Lists {
    revision: i64,
}

/// Answers as if both lists had been read: one without results, one with a similar name.
async fn lists(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Lists>,
) -> Out<Response> {
    let answer = |source: &str, status: &str, candidates: Value| {
        let check = json!({"source_id": source, "status": status, "candidates": candidates,
            "evidence": [{"sha256": digest(&source)}]});
        let payload = json!({ "check": check });
        Evidence::new(EvidenceKind::Screening, source, REVISION, &payload, true, At::now())
    };
    let found = vec![
        answer("OFAC_SDN", "no_name_candidate", json!([]))?,
        answer("UN_SECURITY_COUNCIL", "matched", json!([{"name": "Papeles del Llano"}]))?,
    ];
    let body = AtRevision { expected_revision: form.revision };
    caller.write(|tx| caller.get::<Cases>().capture_screening(tx, &case, &body, found, &key))?;
    Ok(redirect_with(format!("/cases/{case}/verificaciones"), "Listas consultadas"))
}
