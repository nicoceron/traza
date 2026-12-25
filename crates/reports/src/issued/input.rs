//! What a report says, as data. It is written once from one version of a case; the page, the
//! HTML file and the PDF are only ways to set it.

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use traza_cases::{
    Cases,
    buyer::OpportunityEvidence,
    work::{Disposition, Evidence, EvidenceKind, Revision},
};
use traza_db::HashRef;
use traza_kit::{At, Error, Result, digest};

use crate::paper;

pub const DECISION: &str = "Alcance y decisión del cliente";
pub const CHECKS: &str = "Verificaciones e información pendiente";
pub const DEAL: &str = "Calificación comercial";
pub const SUPPLIERS: &str = "Comparación de proveedores";
pub const RENEWALS: &str = "Hipótesis de renovación sin confirmar";
pub const ASSESSMENTS: &str = "Evaluaciones comerciales con referencias";
pub const RELATIONS: &str = "Relaciones privadas declaradas";
pub const PURCHASES: &str = "Señales de compra seleccionadas";
pub const EVIDENCE: &str = "Observaciones retenidas de las fuentes";
const PRIVATE: &str = "private_case_record";

/// What every report about a case leaves clear.
pub(crate) const LIMITS: [&str; 3] = [
    "Que alguien haya revisado un dato no cambia de dónde salió. La huella del archivo prueba que no cambió, no que la fuente tenga la razón ni que siga al día.",
    "Una verificación sin hacer, fallida o sin soporte sigue pendiente. Aparecer en un directorio no prueba que una empresa pueda cumplir.",
    "Las cifras publicadas valen para la población y el periodo que mide cada fuente. No son ventas ni demanda garantizada.",
];

/// A pointer from a report to what it rests on.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Reference {
    pub evidence_id: String,
    pub evidence_type: String,
    pub object_id: String,
    pub source_revision_id: Option<String>,
    pub label: String,
    pub access_class: String,
    pub as_of: Option<At>,
    pub uri: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Claim {
    pub claim_id: String,
    pub claim_type: String,
    pub text: String,
    pub evidence: Vec<Reference>,
    pub query_execution_id: Option<String>,
    pub verified: bool,
    pub verification_codes: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Entry {
    pub label: String,
    pub text: String,
    #[serde(default)]
    pub record: Value,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Section {
    pub title: String,
    #[serde(default)]
    pub classification: String,
    #[serde(default)]
    pub entries: Vec<Entry>,
}

/// The data file of a report.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Input {
    pub contract_version: String,
    pub report_id: String,
    pub template_code: String,
    pub template_version: i64,
    pub template_hash: HashRef,
    pub generated_for: Map<String, Value>,
    pub claims: Vec<Claim>,
    pub sections: Vec<Section>,
    pub caveats: Vec<String>,
    pub source_revision_ids: Vec<String>,
    pub author: String,
    pub reviewer: Option<String>,
    pub generated_at: At,
}

impl Input {
    pub fn section(&self, title: &str) -> Option<&Section> {
        self.sections.iter().find(|section| section.title == title)
    }

    pub fn binding(&self, name: &str) -> Option<&str> {
        self.generated_for.get(name).and_then(Value::as_str)
    }

    /// Version of the case the report speaks about.
    pub fn revision(&self) -> i64 {
        self.generated_for.get("revision").and_then(Value::as_i64).unwrap_or_default()
    }

    /// The file that says what supports each claim.
    pub fn supports(&self) -> Value {
        let mut rows: Vec<Value> = self
            .claims
            .iter()
            .flat_map(|claim| {
                claim.evidence.iter().map(|item| {
                    json!({"claim_id": claim.claim_id, "evidence_id": item.evidence_id,
                        "evidence_type": item.evidence_type, "object_id": item.object_id,
                        "source_revision_id": item.source_revision_id, "resolved": true})
                })
            })
            .collect();
        rows.sort_by_key(ToString::to_string);
        let proof = digest(&json!({"report_id": self.report_id, "evidence": rows, "failures": []}));
        json!({
            "contract_version": "1.0",
            "report_id": self.report_id,
            "verification": {
                "report_id": self.report_id,
                "passed": true,
                "verified_claim_ids": self.claims.iter().map(|claim| &claim.claim_id).collect::<Vec<_>>(),
                "failures": [],
                "evidence_hash": HashRef::new(proof),
            },
            "claims": self.claims.iter().map(|claim| json!({
                "claim_id": claim.claim_id,
                "claim_type": claim.claim_type,
                "query_execution_id": claim.query_execution_id,
                "evidence": claim.evidence,
            })).collect::<Vec<_>>(),
        })
    }
}

/// What the decision allows, in one sentence. Nothing while it is pending.
pub(super) fn outcome(disposition: Disposition) -> Option<&'static str> {
    match disposition {
        Disposition::Pending => None,
        Disposition::NeedsInformation => {
            Some("Falta información para decidir. Este informe no autoriza nada.")
        }
        Disposition::Approved => Some("Aprobada dentro del alcance y la política registrados."),
        Disposition::Conditional => {
            Some("Aprobada con condiciones. Revisa cuáles son y hasta cuándo valen.")
        }
        Disposition::Declined => Some("Rechazada dentro del alcance registrado."),
        Disposition::Expired => Some("La decisión ya venció."),
    }
}

/// What the report of a version says today, also while its decision is pending.
pub fn preview(cases: &Cases, work: &Revision) -> Result<Input> {
    compose(cases, work, "borrador")
}

/// The data of a report about one version of a case.
pub(super) fn compose(cases: &Cases, work: &Revision, report: &str) -> Result<Input> {
    let outcome = outcome(work.content.decision.disposition).unwrap_or_default();
    let Value::Object(generated_for) = json!({
        "case_id": work.case_id,
        "revision": work.revision,
        "title": work.title,
        "sha256": work.sha256,
        "outcome": outcome,
        "decision_at": work.decision_at,
    }) else {
        return Err(Error::internal("report binding must be an object"));
    };
    let claim = Claim {
        claim_id: "retained-case".into(),
        claim_type: "source_fact".into(),
        text: format!(
            "La versión {} del caso {} guarda la decisión y la evidencia de este informe.",
            work.revision, work.case_id
        ),
        evidence: vec![Reference {
            evidence_id: format!("work-{}", work.sha256),
            evidence_type: "source_manifest".into(),
            object_id: format!("{}:{}", work.case_id, work.revision),
            source_revision_id: None,
            label: "Versión guardada del caso".into(),
            access_class: "TENANT_PRIVATE".into(),
            as_of: Some(work.updated_at),
            uri: None,
        }],
        query_execution_id: None,
        verified: true,
        verification_codes: vec!["VERIFIED".into()],
    };
    Ok(Input {
        contract_version: "1.0".into(),
        report_id: report.into(),
        template_code: super::CASE.into(),
        template_version: 1,
        template_hash: HashRef::new(paper::style()),
        generated_for,
        claims: vec![claim],
        sections: sections(cases, work)?,
        caveats: std::iter::once(outcome).chain(LIMITS).map(str::to_owned).collect(),
        source_revision_ids: Vec::new(),
        author: work.updated_by.to_string(),
        reviewer: work.decision_by.as_ref().map(ToString::to_string),
        generated_at: work.updated_at,
    })
}

fn entry(label: &str, record: &impl Serialize) -> Result<Entry> {
    let record = serde_json::to_value(record)?;
    Ok(Entry { label: label.into(), text: paper::words::text(&record), record })
}

fn section(title: &str, entries: Vec<Entry>) -> Section {
    Section { title: title.into(), classification: PRIVATE.into(), entries }
}

fn sections(cases: &Cases, work: &Revision) -> Result<Vec<Section>> {
    let content = &work.content;
    let custody = json!({"owner": content.owner, "note": content.note});
    let mut sections = vec![
        section(
            DECISION,
            vec![
                entry("Alcance", &content.scope)?,
                entry("Decisión, razón y condiciones", &content.decision)?,
                entry("Responsable y notas", &custody)?,
            ],
        ),
        section(
            CHECKS,
            vec![
                entry("Verificaciones, cada una con su origen", &content.checks)?,
                entry("Tareas y soportes", &content.tasks)?,
            ],
        ),
    ];
    let mut single = |title: &str, label: &str, record: Value| -> Result<()> {
        sections.push(section(title, vec![entry(label, &record)?]));
        Ok(())
    };
    if let Some(deal) = &content.qualification {
        single(DEAL, "En qué va la oportunidad y por qué", serde_json::to_value(deal)?)?;
    }
    if let Some(list) = &content.shortlist {
        single(
            SUPPLIERS,
            "Lo que se sabe de cada proveedor. Elegir uno no lo aprueba",
            serde_json::to_value(list)?,
        )?;
    }
    if !content.renewal_reviews.is_empty() {
        single(
            RENEWALS,
            "Contratos que podrían volver a contratarse. No es un anuncio de la entidad",
            serde_json::to_value(&content.renewal_reviews)?,
        )?;
    }
    if !content.commercial_assessments.is_empty() {
        single(
            ASSESSMENTS,
            "Lo que concluyó una persona a partir de citas exactas, en la fecha de esta versión",
            serde_json::to_value(&content.commercial_assessments)?,
        )?;
    }
    if !content.relationship_assertions.is_empty() {
        single(
            RELATIONS,
            "Relaciones que registró el equipo. No son hechos públicos",
            serde_json::to_value(&content.relationship_assertions)?,
        )?;
    }
    for item in &work.evidence {
        sections.extend(published(cases, item)?);
    }
    let kept = work.evidence.iter().map(retained).collect::<Result<Vec<_>>>()?;
    sections.push(section(EVIDENCE, kept));
    Ok(sections)
}

/// Readable text of evidence that has its own drawing. The complete record is kept once, with
/// the rest of the evidence.
fn published(cases: &Cases, item: &Evidence) -> Result<Option<Section>> {
    let entries = match item.kind {
        EvidenceKind::Procurement => {
            let saved = OpportunityEvidence::read(item)?;
            let rows = saved.chosen().map(|row| {
                let record = serde_json::to_value(row)?;
                Ok(Entry {
                    label: row.buyer_name.clone(),
                    text: paper::words::text(&record),
                    record,
                })
            });
            return Ok(Some(section(PURCHASES, rows.collect::<Result<_>>()?)));
        }
        EvidenceKind::Market | EvidenceKind::Survey | EvidenceKind::Scenario => vec![Entry {
            label: item.kind.label().into(),
            text: cases.show(item).map_or_else(
                || paper::words::text(&Value::Object(item.payload.clone())),
                |drawn| paper::blocks::text(&drawn.into_string()),
            ),
            record: json!({"evidence_id": item.evidence_id, "sha256": item.sha256}),
        }],
        _ => return Ok(None),
    };
    Ok(Some(section(&format!("{}. {}", item.kind.label(), item.title()), entries)))
}

fn retained(item: &Evidence) -> Result<Entry> {
    let label = match item.kind {
        EvidenceKind::PrivateList => {
            let list = item.payload.get("list").unwrap_or(&Value::Null);
            let version = list["version"].as_i64().unwrap_or_default();
            format!("Lista propia {}, versión {version}", list["name"].as_str().unwrap_or_default())
        }
        _ => item.title(),
    };
    Ok(Entry {
        label,
        text: format!(
            "Fuente: {}\nVersión de la fuente: {}\nLeída: {}\nRespuesta completa: {}\nReferencia: {}\nSHA-256: {}",
            item.source_identity,
            item.source_revision,
            item.observed_at.stamp(),
            if item.complete { "Sí" } else { "No" },
            item.evidence_id,
            item.sha256,
        ),
        record: without_entries(serde_json::to_value(item)?),
    })
}

/// Evidence as a report keeps it. Who is on a list of the workspace stays in the case, so a
/// comparison only says how many entries matched, and its complete digest says which one it was.
pub(super) fn without_entries(mut item: Value) -> Value {
    let private = item["kind"] == EvidenceKind::PrivateList.as_str();
    let found = item["payload"]["candidates"].as_array().map_or(0, Vec::len);
    if private && found > 0 {
        let complete = item["sha256"].take();
        let kept = &mut item["payload"];
        kept["candidates"] = json!([]);
        kept["candidates_withheld"] = found.into();
        kept["complete_sha256"] = complete;
        item["sha256"] = digest(kept).into();
    }
    item
}
