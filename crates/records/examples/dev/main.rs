//! `cargo run -p traza-records --example dev` and open <http://localhost:3914/cases>.
//!
//! Starts with made-up companies, a case to check one of them, the policy it follows and a
//! published form, so that files, requests and owners can be tried at once.

mod lifecycle;
mod search;

use chrono::Months;
use serde_json::json;
use traza_cases::{
    Cases, Found, Hook,
    policy::{ApplyPolicy, PolicyContent, PublishPolicy},
    work::{Content, CreateWork, Evidence, EvidenceKind, Kind, Scope},
};
use traza_db::{Actor, Db, Key, Tx};
use traza_kit::{At, Identifier, List, Result, Str, digest, time};
use traza_records::template::{self, Publish};
use traza_web::App;

const PORT: u16 = 3914;
const COMPANIES: [(&str, &str, &str); 5] = [
    ("Papeles del Llano SAS", "999000101", "Bogotá D.C."),
    ("Oficina Clara Ltda", "999000102", "Medellín"),
    ("Suministros Andinos de Muestra SAS", "999000103", "Cali"),
    ("Construcciones Río Claro SAS", "999000104", "Bucaramanga"),
    ("Café Monte Verde SAS", "999000105", "Manizales"),
];

/// Stands in for the company directory.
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
    let known = COMPANIES.into_iter().find(|(name, ..)| candidate(name) == **id);
    let (name, nit, city) = known.unwrap_or(COMPANIES[0]);
    let payload = json!({"name": name, "tax_id": nit, "city": city, "sample": true});
    Evidence::new(EvidenceKind::Directory, id, "muestra-1", &payload, true, At::now())
}

fn key(name: &str) -> Result<Key> {
    Key::new(format!("muestra-{name}"))
}

/// A policy that asks a person for a document.
fn policy(tx: &Tx, cases: &Cases) -> Result<ApplyPolicy> {
    let content: PolicyContent = serde_json::from_value(json!({
        "name": "Verificación básica de proveedores",
        "purpose": "Confirmar quién es la empresa antes de contratarla.",
        "subject_type": "legal_entity",
        "jurisdiction": "Colombia",
        "checks": [{
            "check_id": "manual-existencia",
            "source_id": "manual-existencia",
            "label": "Certificado de existencia y representación",
            "requirement": "required",
            "collection": "manual_evidence",
            "freshness_hours": 720,
            "rationale": "Muestra quién puede firmar por la empresa.",
        }],
        "change_reason": "Primera versión de muestra.",
    }))?;
    let draft = cases.create_policy(tx, &content, &key("politica")?)?;
    let publish = PublishPolicy {
        expected_revision: draft.revision,
        content_sha256: traza_cases::digest_of(&draft.content)?,
    };
    let published = cases.publish_policy(tx, &draft.policy_id, &publish, &key("publicar")?)?;
    Ok(ApplyPolicy {
        expected_revision: 1,
        policy_id: published.policy_id,
        policy_revision: published.revision,
        policy_sha256: published.sha256,
    })
}

/// Someone wants to buy paper from the first company.
fn counterparty(tx: &Tx, cases: &Cases) -> Result<()> {
    let (name, ..) = COMPANIES[0];
    let question = "¿Podemos comprarle la papelería del año a esta empresa?";
    let mut scope = Scope::new(Str::clip(question), Str::clip("Bogotá D.C."), time::today());
    scope.relationship = Str::clip("Proveedor");
    scope.activity = Str::clip("Suministro de papelería");
    let id = traza_cases::ident(&candidate(name))?;
    let body = CreateWork {
        kind: Kind::Relationship,
        title: Str::clip(format!("Verificación de {name}")),
        content: Content::new(traza_cases::ident("usr_local")?, scope),
        opportunity_case_id: None,
        candidate_ids: List::new(vec![id.clone()]).map_err(traza_kit::Error::internal)?,
        market_query: Str::default(),
        market_family: Str::default(),
    };
    let work = cases.create(tx, &body, vec![company(&id)?], &key("caso")?)?;
    let apply = ApplyPolicy { expected_revision: work.revision, ..policy(tx, cases)? };
    cases.apply_policy(tx, &work.case_id, &apply, &key("aplicar")?)?;
    Ok(())
}

/// The form that asks a supplier who it is.
fn form(tx: &Tx) -> Result<()> {
    let end = time::today() + Months::new(12);
    let content: template::Content = serde_json::from_value(json!({
        "name": "Vinculación de proveedores",
        "purpose_notice": "Usamos estos datos solo para decidir si contratamos con tu empresa y para cumplir nuestras obligaciones como comprador.",
        "retention_notice": "Los guardamos durante la relación comercial y los eliminamos cuando termina el plazo de conservación del caso.",
        "attestation_text": "Declaro que la información y los documentos entregados son veraces, completos y corresponden a la organización que represento.",
        "fields": [
            {"field_id": "nit", "label": "NIT de la empresa", "kind": "identifier",
                "help": "Con el dígito de verificación.", "max_length": 20},
            {"field_id": "tamano", "label": "Tamaño de la empresa", "kind": "choice",
                "choices": ["Micro", "Pequeña", "Mediana", "Grande"]},
            {"field_id": "actividad", "label": "A qué se dedica la empresa", "kind": "long_text",
                "max_length": 1000},
            {"field_id": "resolucion", "label": "Resolución de facturación", "kind": "text",
                "required": false, "max_length": 100,
                "when": [{"field": "relationship", "operator": "in",
                    "values": ["Proveedor", "Aliado"]}]},
        ],
        "documents": [
            {"document_key": "existencia", "label": "Certificado de existencia y representación",
                "description": "Con menos de 30 días.",
                "accepted_media_types": ["application/pdf", "image/png", "image/jpeg"]},
            {"document_key": "banco", "label": "Certificación bancaria", "required": false},
        ],
        "request_ownership": true,
        "request_validity_days": 14,
        "valid_until": end,
        "change_reason": "Primera versión de muestra.",
    }))?;
    let draft = template::create(tx, &content, &key("formulario")?)?;
    let publish = Publish {
        expected_revision: draft.revision,
        content_sha256: traza_cases::digest_of(&draft.content)?,
    };
    template::publish(tx, &draft.template_id, &publish, &key("publicar-formulario")?)?;
    Ok(())
}

fn fill(db: &Db, cases: &Cases) -> Result<()> {
    let actor = Actor::person("usr_local", Some("cpdi-default"), "sample");
    db.write(&actor, |tx| {
        if tx.exists("SELECT 1 FROM work_revision", [])? {
            return Ok(());
        }
        counterparty(tx, cases)?;
        form(tx)
    })
}

/// Whether the slice of cases already serves this operation.
fn known(operation: &str) -> bool {
    let (_, operations) = traza_cases::routes().into_parts();
    operations.iter().any(|known| known.id == operation)
}

#[tokio::main]
async fn serve() -> Result<()> {
    for (name, ..) in COMPANIES {
        let id = candidate(name);
        println!("{name}: http://localhost:{PORT}/cases/nuevo?tipo=relationship&empresa={id}");
    }
    let routes = traza_cases::routes().merge(traza_records::routes());
    let routes = search::beside(lifecycle::beside(routes));
    traza_access::dev::serve(PORT, &[], routes, |app| {
        let cases = Cases::new().hook(Sample).hook(traza_records::Hooks);
        fill(&app.db, &cases).expect("the samples are valid");
        traza_records::install(app.with(cases))
    })
    .await
}

fn main() -> Result<()> {
    traza_records::reader::answer_and_exit();
    serve()
}
