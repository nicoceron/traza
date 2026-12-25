//! Reports about one exact piece of evidence: it is about someone else, it means something else,
//! a source is missing or it has nothing to do with the question. They never change the case.

use serde::{Deserialize, Serialize};
use traza_cases::{Cases, folder, folder::VISIBLE};
use traza_db::{Event, Key, Tx, sealed};
use traza_kit::{At, Digest, Error, Identifier, Page, Result, Str, choice, unchecked};
use traza_source::record::{self, Sealed};

const RECEIPTS: &str = "product_feedback_operation";
const BYTES: usize = 16_384;
/// What a new report says until somebody reads it.
const RECEIVED: &str = "Recibido para revisión; no cambia la evidencia ni la identidad.";

choice! {
    pub enum Category {
        Subject = "wrong_subject" => "Es de otra empresa o entidad",
        Meaning = "wrong_meaning" => "Significa otra cosa",
        Source = "missing_source" => "Falta una fuente",
        Irrelevant = "irrelevant_result" => "No tiene que ver con el caso",
    }
}

choice! {
    pub enum State {
        Open = "open" => "Por revisar",
        Reviewing = "in_review" => "En revisión",
        Resolved = "resolved" => "Atendido",
        Declined = "declined" => "Descartado",
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Submit {
    pub case_id: Identifier,
    pub case_revision: i64,
    pub case_sha256: Digest,
    pub evidence_id: Identifier,
    pub evidence_sha256: Digest,
    pub category: Category,
    pub explanation: Str<3, 2000>,
    pub expected_behavior: Str<3, 2000>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Triage {
    pub expected_revision: i64,
    pub status: State,
    pub rationale: Str<3, 2000>,
}
unchecked!(Submit, Triage);

/// A report as it stood after one decision about it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Report {
    pub schema_version: String,
    pub feedback_id: String,
    pub tenant_id: String,
    pub revision: i64,
    pub submission: Submit,
    pub status: State,
    pub rationale: String,
    pub submitted_by: String,
    pub updated_by: String,
    pub updated_at: At,
    pub previous_sha256: Option<String>,
    pub sha256: String,
}

/// Stored reports. The object repeats what the columns say, so an edited row does not open.
const READ: &str = "SELECT f.payload_json, f.sha256, json_object(
        'tenant_id', f.tenant_id, 'feedback_id', f.feedback_id, 'revision', f.revision,
        'status', f.status, 'updated_by', f.actor_id,
        'submission', json_set(json_extract(f.payload_json, '$.submission'),
            '$.case_id', f.case_id),
        'previous_sha256', (SELECT p.sha256 FROM product_feedback_revision p
            WHERE p.tenant_id = f.tenant_id AND p.feedback_id = f.feedback_id
              AND p.revision = f.revision - 1))
    FROM product_feedback_revision f";
/// Keeps only the last decision about each report.
const NEWEST: &str = "f.revision = (SELECT MAX(x.revision) FROM product_feedback_revision x
    WHERE x.tenant_id = f.tenant_id AND x.feedback_id = f.feedback_id)";

/// Opens a report and checks that the evidence it talks about is still the same one.
fn open(tx: &Tx, cases: &Cases, row: &Sealed) -> Result<Report> {
    let report: Report = row.open().ok_or_else(|| {
        Error::integrity("FEEDBACK_INTEGRITY_INVALID", "Un reporte cambió después de guardarse.")
    })?;
    folder::visible(tx, &report.submission.case_id)?;
    bound(tx, cases, &report.submission)?;
    Ok(report)
}

/// The exact evidence, in the exact version of the case that the person was looking at.
fn bound(tx: &Tx, cases: &Cases, about: &Submit) -> Result<()> {
    let work = cases.get(tx, &about.case_id, Some(about.case_revision))?;
    if work.sha256 != about.case_sha256 {
        return Err(Error::conflict(
            "FEEDBACK_CASE_MISMATCH",
            "Esa versión del caso no es la que estabas viendo. Ábrelo de nuevo.",
        ));
    }
    let evidence = work.evidence(&about.evidence_id);
    if evidence.is_some_and(|item| item.sha256 == about.evidence_sha256) {
        return Ok(());
    }
    Err(Error::conflict(
        "FEEDBACK_EVIDENCE_MISMATCH",
        "Esa evidencia no es la que estabas viendo. Abre el caso de nuevo.",
    ))
}

/// A report as it stands, or as one exact decision left it.
pub fn get(tx: &Tx, cases: &Cases, id: &str, revision: Option<i64>) -> Result<Report> {
    tx.require("case:read")?;
    let row = tx.one(
        &format!(
            "{READ} WHERE f.tenant_id = ?1 AND f.feedback_id = ?2
               AND (?3 IS NULL OR f.revision = ?3)
             ORDER BY f.revision DESC LIMIT 1"
        ),
        (tx.tenant()?, id, revision),
        Sealed::from_row,
    )?;
    let row = row.ok_or_else(|| Error::missing("FEEDBACK_NOT_FOUND", "Ese reporte no existe."))?;
    open(tx, cases, &row)
}

/// Reports about a case, by identifier.
pub fn list(
    tx: &Tx,
    cases: &Cases,
    case: &str,
    after: Option<&str>,
    limit: usize,
) -> Result<Page<Report>> {
    tx.require("case:read")?;
    folder::visible(tx, case)?;
    let rows = tx.all(
        &format!(
            "{READ} WHERE f.tenant_id = ?1 AND f.case_id = ?2 AND f.feedback_id > ?3 AND {NEWEST}
             ORDER BY f.feedback_id LIMIT ?4"
        ),
        (tx.tenant()?, case, after.unwrap_or_default(), limit as i64 + 1),
        Sealed::from_row,
    )?;
    let items = rows.iter().map(|row| open(tx, cases, row)).collect::<Result<_>>()?;
    Ok(record::page(items, limit, |last: &Report| last.feedback_id.clone()))
}

/// Decisions about a report, newest first.
pub fn history(
    tx: &Tx,
    cases: &Cases,
    id: &str,
    before: Option<i64>,
    limit: usize,
) -> Result<Page<Report>> {
    get(tx, cases, id, None)?;
    let rows = tx.all(
        &format!(
            "{READ} WHERE f.tenant_id = ?1 AND f.feedback_id = ?2
               AND (?3 IS NULL OR f.revision < ?3)
             ORDER BY f.revision DESC LIMIT ?4"
        ),
        (tx.tenant()?, id, before, limit as i64 + 1),
        Sealed::from_row,
    )?;
    let items = rows.iter().map(|row| open(tx, cases, row)).collect::<Result<_>>()?;
    Ok(record::page(items, limit, |last: &Report| last.revision.to_string()))
}

/// How many reports nobody has settled, in the cases that this person may open.
pub fn unsettled(tx: &Tx) -> Result<i64> {
    tx.require("case:read")?;
    tx.count(
        &format!(
            "SELECT COUNT(*) FROM product_feedback_revision f
             JOIN cases_case c ON c.tenant_id = f.tenant_id AND c.case_id = f.case_id
             WHERE f.tenant_id = ?1 AND f.status IN ('open', 'in_review') AND {NEWEST} AND {VISIBLE}"
        ),
        [tx.tenant()?],
    )
}

/// Those reports with the title of their case, oldest first.
pub fn pending(tx: &Tx, cases: &Cases, limit: usize) -> Result<Vec<(Report, String)>> {
    tx.require("case:read")?;
    let rows = tx.all(
        &format!(
            "{READ} JOIN cases_case c ON c.tenant_id = f.tenant_id AND c.case_id = f.case_id
             WHERE f.tenant_id = ?1 AND f.status IN ('open', 'in_review') AND {NEWEST} AND {VISIBLE}
             ORDER BY cpdi_utc_deadline(json_extract(f.payload_json, '$.updated_at'))
             LIMIT ?2"
        ),
        (tx.tenant()?, limit as i64),
        Sealed::from_row,
    )?;
    rows.iter()
        .map(|row| {
            let report = open(tx, cases, row)?;
            let title = "SELECT title FROM cases_case WHERE tenant_id = ? AND case_id = ?";
            let title = tx.value(title, (tx.tenant()?, &report.submission.case_id))?;
            Ok((report, title.unwrap_or_default()))
        })
        .collect()
}

/// What a command with this key already produced.
pub fn operation(tx: &Tx, cases: &Cases, key: &str, request: &str) -> Result<Option<Report>> {
    tx.require("case:read")?;
    let differs =
        || Error::conflict("FEEDBACK_OPERATION_MISMATCH", "Esa clave ya se usó para otro reporte.");
    let Some((action, id, revision)) = record::receipt(tx, RECEIPTS, key, request, differs)? else {
        return Ok(None);
    };
    tx.require(if action == "submit" { "case:write" } else { "quality:review" })?;
    get(tx, cases, &id, Some(revision)).map(Some)
}

pub fn submit(tx: &Tx, cases: &Cases, body: &Submit, key: &Key) -> Result<Report> {
    tx.require("case:write")?;
    let request = record::request("submit", body);
    if let Some(done) = operation(tx, cases, key.as_str(), &request)? {
        return Ok(done);
    }
    folder::visible(tx, &body.case_id)?;
    bound(tx, cases, body)?;
    let first = Report {
        schema_version: "product-feedback/1".into(),
        feedback_id: tx.id("feedback"),
        tenant_id: tx.tenant()?.into(),
        revision: 0,
        submission: body.clone(),
        status: State::Open,
        rationale: RECEIVED.into(),
        submitted_by: tx.principal_id()?.into(),
        updated_by: String::new(),
        updated_at: tx.now(),
        previous_sha256: None,
        sha256: String::new(),
    };
    append(tx, ("submit", key, &request), first)
}

/// Decides what happens with a report. The evidence of the case stays as it was.
pub fn triage(tx: &Tx, cases: &Cases, id: &str, body: &Triage, key: &Key) -> Result<Report> {
    tx.require("quality:review")?;
    let request = record::request(&format!("triage:{id}"), body);
    if let Some(done) = operation(tx, cases, key.as_str(), &request)? {
        return Ok(done);
    }
    let prior = get(tx, cases, id, None)?;
    if prior.revision != body.expected_revision {
        return Err(Error::conflict(
            "FEEDBACK_VERSION_CONFLICT",
            "Alguien ya decidió sobre este reporte. Ábrelo de nuevo.",
        ));
    }
    if prior.status == body.status {
        return Err(Error::invalid(
            "FEEDBACK_STATE_UNCHANGED",
            "El reporte ya está así. Elige otro estado.",
        )
        .on("status"));
    }
    let next = Report { status: body.status, rationale: body.rationale.to_string(), ..prior };
    append(tx, ("triage", key, &request), next)
}

/// Saves the next decision. Its number, its author, its instant and its seal come from here.
fn append(tx: &Tx, (action, key, command): (&str, &Key, &str), mut next: Report) -> Result<Report> {
    next.previous_sha256 = (next.revision > 0).then(|| next.sha256.clone());
    next.revision += 1;
    next.updated_by = tx.principal_id()?.into();
    next.updated_at = tx.now();
    let (payload, sha256) = sealed(&next, "sha256")?;
    next.sha256 = sha256;
    if payload.len() > BYTES {
        return Err(Error::invalid(
            "FEEDBACK_TOO_LARGE",
            "Es demasiado largo. Explícalo con menos texto.",
        ));
    }
    let case = &next.submission.case_id;
    tx.run(
        "INSERT INTO product_feedback_revision VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            &next.tenant_id,
            &next.feedback_id,
            next.revision,
            case,
            next.status,
            &next.updated_by,
            &next.sha256,
            payload,
        ),
    )?;
    record::remember(tx, RECEIPTS, key, command, (action, &next.feedback_id, next.revision))?;
    let verb = if action == "submit" { "case:write" } else { "quality:review" };
    tx.audit(
        Event::new(&format!("product_feedback.{action}"), verb, "case", case)
            .reason("evidence_bound_product_feedback")
            .meta("feedback_id", &next.feedback_id)
            .meta("revision", next.revision)
            .meta("sha256", &next.sha256)
            .meta("case_revision", next.submission.case_revision),
    )?;
    Ok(next)
}
