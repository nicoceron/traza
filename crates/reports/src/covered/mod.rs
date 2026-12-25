//! A copy of a report with some parts covered, for someone outside the workspace.
//!
//! The copy is written again from the parts that stay. What was covered is not in it: not on
//! the page, not in the files and not in what the files say about themselves.

pub mod api;
mod copy;

pub use copy::{Order, draft, input, order};

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_cases::seal;
use traza_db::{Event, Key, Tx};
use traza_kit::{At, Check, Digest, Error, Identifier, List, Result, Rule, digest, rule};
use traza_web::App;

use crate::issued::{self, CASE, COVERED, Field, Request, Source, fields, state};

/// What every covered copy leaves clear.
pub(crate) const LIMITS: [&str; 5] = [
    "Es una copia con partes cubiertas. No reemplaza el informe original.",
    "Que algo no aparezca aquí no prueba que no exista, ni que no haya riesgo.",
    "Las partes que salen están tal como en el original, con su misma fecha de corte. No se consultó nada nuevo.",
    "Cada parte sale completa, también los nombres y las notas que tenga.",
    "Una copia descargada ya no se puede retirar.",
];

/// The exact report a copy or a view comes from.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Binding {
    pub tenant_id: Identifier,
    pub case_id: Identifier,
    pub case_revision: i64,
    pub work_sha256: Digest,
    pub report_id: Identifier,
    pub report_version: i64,
    pub input_sha256: Digest,
    pub template_code: String,
    pub template_version: i64,
    pub template_sha256: Digest,
    pub cutoff: At,
}

/// A finished report as the parts it is made of.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct View {
    pub schema_version: String,
    pub binding: Binding,
    pub title: String,
    pub author: String,
    pub reviewer: Option<String>,
    pub caveats: Vec<String>,
    pub fields: Vec<Field>,
    pub derivative: bool,
    pub parent_report_id: Option<Identifier>,
    pub sha256: Digest,
}

/// The parts that stay visible.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Choice {
    pub parent_version: i64,
    pub parent_input_sha256: Digest,
    pub field_ids: List<String, 100>,
}

impl Check for Choice {
    fn check(&self) -> Result<(), Rule> {
        let ids = &self.field_ids;
        rule!(!ids.is_empty(), "LIST_EMPTY", "field_ids");
        rule!(ids.iter().all(|id| named(id)), "REPORT_FIELD_ID_INVALID", "field_ids");
        rule!(
            ids.windows(2).all(|pair| pair[0] < pair[1]),
            "REPORT_FIELD_SELECTION_MUST_BE_SORTED_UNIQUE",
            "field_ids"
        );
        Ok(())
    }
}

/// Whether a text has the shape of the name of a part.
fn named(id: &str) -> bool {
    const WHOLE: [&str; 10] = [
        "decision",
        "owner",
        "note",
        "checks",
        "tasks",
        "qualification",
        "shortlist",
        "commercial_assessments",
        "relationship_assertions",
        "renewal_reviews",
    ];
    let small = |text: &str| text.bytes().all(|b| b.is_ascii_lowercase() || b == b'_');
    let plain =
        |text: &str| text.bytes().all(|b| b.is_ascii_alphanumeric() || b"._:-".contains(&b));
    let part = id.strip_prefix("scope.").is_some_and(|name| !name.is_empty() && small(name))
        || id.strip_prefix("evidence:").is_some_and(|name| !name.is_empty() && plain(name));
    id.len() <= 200 && (part || WHOLE.contains(&id))
}

/// The same choice, with the digest of the preview that was read before confirming.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Confirmed {
    pub parent_version: i64,
    pub parent_input_sha256: Digest,
    pub field_ids: List<String, 100>,
    pub preview_sha256: Digest,
}

impl Confirmed {
    fn choice(&self) -> Choice {
        Choice {
            parent_version: self.parent_version,
            parent_input_sha256: self.parent_input_sha256.clone(),
            field_ids: self.field_ids.clone(),
        }
    }
}

impl Check for Confirmed {
    fn check(&self) -> Result<(), Rule> {
        self.choice().check()
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Preview {
    pub schema_version: String,
    pub parent: Binding,
    pub fields: Vec<Field>,
    pub omitted_fields: i64,
    pub policy_sha256: Digest,
    pub mandatory_caveats: Vec<String>,
    pub sha256: Digest,
}

/// Proof of which parts of which report a copy has. It never says what was covered.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Receipt {
    pub schema_version: String,
    pub report_id: Identifier,
    pub parent: Binding,
    pub field_ids: Vec<String>,
    pub policy_sha256: Digest,
    pub preview_sha256: Digest,
    pub created_by: Identifier,
    pub created_at: At,
    pub operation_key_sha256: Digest,
    pub request_sha256: Digest,
    pub sha256: Digest,
}

fn policy(ids: &[String]) -> String {
    digest(&json!({"schema_version": "report-redaction-policy/1", "field_ids": ids}))
}

fn binding(source: &Source) -> Value {
    let (work, input) = (&source.work, &source.input);
    json!({
        "tenant_id": work.tenant_id,
        "case_id": work.case_id,
        "case_revision": work.revision,
        "work_sha256": work.sha256,
        "report_id": source.state.report_id,
        "report_version": source.state.version,
        "input_sha256": source.input_sha256,
        "template_code": input.template_code,
        "template_version": input.template_version,
        "template_sha256": input.template_hash.hex_digest,
        "cutoff": input.generated_at,
    })
}

/// A finished report as its parts.
pub fn view(tx: &Tx, source: &Source) -> Result<View> {
    let input = &source.input;
    let fields = fields::of(input)?;
    let mut parent = None;
    if input.template_code == COVERED {
        let receipt = receipt(tx, &source.state.report_id)?;
        let same = input.binding("derivative_sha256") == Some(receipt.sha256.as_str())
            && fields.iter().map(|field| &field.field_id).eq(&receipt.field_ids);
        if !same {
            return Err(damaged());
        }
        parent = Some(receipt.parent.report_id);
    }
    seal(&json!({
        "schema_version": "retained-report-view/1",
        "binding": binding(source),
        "title": input.binding("title").unwrap_or("Informe"),
        "author": input.author,
        "reviewer": input.reviewer,
        "caveats": input.caveats,
        "fields": fields,
        "derivative": parent.is_some(),
        "parent_report_id": parent,
    }))
}

/// Exactly what a copy would say, before making it.
pub fn preview(source: &Source, choice: &Choice) -> Result<Preview> {
    if source.input_sha256 != *choice.parent_input_sha256 {
        return Err(changed());
    }
    // A copy of a copy would hide from whom the first one was covered.
    if source.input.template_code != CASE {
        return Err(Error::invalid(
            "REPORT_REDACTION_UNSUPPORTED",
            "Esta ya es una copia con partes cubiertas. Haz la nueva desde el informe original.",
        ));
    }
    let all = fields::of(&source.input)?;
    let kept: Vec<&Field> =
        all.iter().filter(|field| choice.field_ids.contains(&field.field_id)).collect();
    if kept.len() != choice.field_ids.len() {
        return Err(Error::invalid(
            "REPORT_REDACTION_FIELD_INVALID",
            "Elige solo partes que estén en este informe.",
        ));
    }
    seal(&json!({
        "schema_version": "report-redaction-preview/1",
        "parent": binding(source),
        "fields": kept,
        "omitted_fields": all.len() - kept.len(),
        "policy_sha256": policy(&choice.field_ids),
        "mandatory_caveats": LIMITS.into_iter().chain(issued::LIMITS).collect::<Vec<_>>(),
    }))
}

/// Asks for a copy with only the chosen parts. Its files are prepared next.
pub fn create(
    tx: &Tx,
    app: &App,
    case: &str,
    report: &str,
    body: &Confirmed,
    key: &Key,
) -> Result<Receipt> {
    tx.require("report:create")?;
    let (tenant, person) = (tx.tenant()?, tx.principal_id()?);
    let request = digest(&json!({
        "action": "report_derivative", "case_id": case, "parent_report_id": report, "body": body,
    }));
    if let Some(known) = asked(tx, key.as_str(), &request)? {
        return Ok(known);
    }
    let source = issued::source(tx, app, case, report, Some(body.parent_version))?;
    let preview = preview(&source, &body.choice())?;
    if preview.sha256 != body.preview_sha256 {
        return Err(changed());
    }
    let id =
        format!("report_{}", &digest(&json!([tenant, person, key.as_str(), "redacted"]))[..32]);
    let receipt: Receipt = seal(&json!({
        "schema_version": "report-derivative/1",
        "report_id": id,
        "parent": preview.parent,
        "field_ids": body.field_ids,
        "policy_sha256": preview.policy_sha256,
        "preview_sha256": preview.sha256,
        "created_by": person,
        "created_at": tx.now(),
        "operation_key_sha256": digest(&key.as_str()),
        "request_sha256": request,
    }))?;
    let mut parameters = issued::parameters(&source.work);
    parameters["derivative_sha256"] = receipt.sha256.as_str().into();
    let request = Request::new(tx, &id, COVERED, 1, "es-CO", parameters)?;
    state::create(tx, &request, key)?;
    keep(tx, &receipt)?;
    Ok(receipt)
}

fn keep(tx: &Tx, receipt: &Receipt) -> Result<()> {
    let parent = &receipt.parent;
    let (tenant, revision) = (tx.tenant()?, parent.case_revision);
    tx.run(
        "INSERT INTO work_report VALUES (?, ?, ?, ?, ?)",
        (tenant, &*parent.case_id, revision, &*receipt.report_id, tx.now()),
    )?;
    tx.run(
        "INSERT INTO report_derivative VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tenant,
            &*receipt.report_id,
            &*parent.report_id,
            &*parent.case_id,
            revision,
            &*receipt.created_by,
            receipt.operation_key_sha256.as_str(),
            receipt.request_sha256.as_str(),
            traza_kit::canonical(receipt),
            receipt.sha256.as_str(),
        ),
    )?;
    let event = Event::new("report.derivative_requested", "report:create", "case", &parent.case_id)
        .reason("explicit_selected_fields")
        .meta("report_id", &receipt.report_id)
        .meta("parent_report_id", &parent.report_id)
        .meta("parent_input_sha256", parent.input_sha256.as_str())
        .meta("policy_sha256", receipt.policy_sha256.as_str());
    tx.audit(event)?;
    Ok(())
}

const ROW: &str = "SELECT payload_json, payload_sha256, report_id, parent_report_id, case_id,
    case_revision, principal_id, operation_key_sha256, request_sha256 FROM report_derivative";

/// Reads a receipt and checks that its row says the same.
fn load(tx: &Tx, filter: &str, value: &str) -> Result<Option<Receipt>> {
    let row = tx.one(
        &format!("{ROW} WHERE tenant_id = ? AND {filter} = ?"),
        (tx.tenant()?, value),
        |row| {
            let texts = [1, 2, 3, 4, 6, 7, 8].map(|index| row.get::<_, String>(index));
            let texts = texts.into_iter().collect::<Result<Vec<_>, _>>()?;
            Ok((row.get::<_, String>(0)?, row.get::<_, i64>(5)?, texts))
        },
    )?;
    let Some((payload, revision, texts)) = row else { return Ok(None) };
    let hash = &texts[0];
    let intact = traza_kit::canon::verify_sealed(&payload, "sha256", hash).is_ok();
    let receipt: Receipt = serde_json::from_str(&payload).map_err(|_| damaged())?;
    let told = [
        receipt.sha256.as_str(),
        &receipt.report_id,
        &receipt.parent.report_id,
        &receipt.parent.case_id,
        &receipt.created_by,
        receipt.operation_key_sha256.as_str(),
        receipt.request_sha256.as_str(),
    ];
    let same = receipt.parent.case_revision == revision && texts.iter().eq(told);
    if intact && same { Ok(Some(receipt)) } else { Err(damaged()) }
}

/// Which parts a copy has, and of which report.
pub fn receipt(tx: &Tx, report: &str) -> Result<Receipt> {
    load(tx, "report_id", report)?.ok_or_else(|| {
        Error::missing("REPORT_DERIVATIVE_NOT_FOUND", "Este informe no es una copia de otro.")
    })
}

/// The last copies made from a report, newest first.
pub fn copies(tx: &Tx, report: &str) -> Result<Vec<Receipt>> {
    let ids = tx.values::<String>(
        "SELECT d.report_id FROM report_derivative d
         JOIN reports_report_request r ON r.report_id = d.report_id
         JOIN work_report w ON w.report_id = d.report_id
         WHERE d.tenant_id = ? AND d.parent_report_id = ? AND r.status <> 'failed'
           AND NOT EXISTS (SELECT 1 FROM report_removal_member m WHERE m.report_id = d.report_id)
         ORDER BY w.requested_at DESC LIMIT 20",
        (tx.tenant()?, report),
    )?;
    ids.iter().map(|id| receipt(tx, id)).collect()
}

/// The copy that a key already asked for, when the command was the same.
pub fn asked(tx: &Tx, key: &str, request: &str) -> Result<Option<Receipt>> {
    tx.require("report:create")?;
    let Some(known) = load(tx, "operation_key_sha256", &digest(&key))? else { return Ok(None) };
    if *known.created_by != *tx.principal_id()? || *known.request_sha256 != *request {
        return Err(Error::conflict(
            "REPORT_DERIVATIVE_OPERATION_CONFLICT",
            "Esa clave ya se usó para una copia distinta.",
        ));
    }
    Ok(Some(known))
}

fn changed() -> Error {
    Error::conflict(
        "REPORT_REDACTION_PREVIEW_CHANGED",
        "El informe cambió desde que viste la copia. Revísala otra vez antes de crearla.",
    )
}

pub(crate) fn damaged() -> Error {
    Error::integrity("REPORT_DERIVATIVE_INTEGRITY", "El registro de esta copia está dañado.")
}
