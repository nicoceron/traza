//! Reports of a case: one exact version of the case turned into files that never change.

pub mod api;
pub mod fields;
pub(crate) mod input;
pub(crate) mod open;
mod run;
pub(crate) mod state;

pub use fields::Field;
pub(crate) use input::LIMITS;
pub use input::{Claim, Entry, Input, Reference, Section, preview};
pub use open::{Copy, Source, open, source};
pub use run::{finish, run};
pub use state::{FileKind, ReportFile, ReportResult, Request, State, Status};

use serde::Serialize;
use serde_json::{Value, json};
use traza_cases::{Cases, folder, work::Revision};
use traza_db::{Event, Key, Tx};
use traza_kit::{At, Error, Identifier, Result, digest};

/// Report written from one version of a case.
pub const CASE: &str = "case_workflow_v1";
/// Copy of a report with some parts covered.
pub const COVERED: &str = "case_workflow_redacted_v1";

/// A report and the exact version of the case it speaks about.
#[derive(Debug, Clone, Serialize)]
pub struct CaseReport {
    pub tenant_id: Identifier,
    pub case_id: Identifier,
    pub revision: i64,
    pub work_sha256: traza_kit::Digest,
    pub state: State,
}

#[derive(Debug, Clone, Serialize)]
pub struct Listed {
    pub revision: i64,
    pub state: State,
}

/// Which case and version a report belongs to, and when it was asked for.
#[derive(Debug, Clone)]
pub struct Bound {
    pub case_id: String,
    pub revision: i64,
    pub requested_at: At,
}

/// Asks for the report of one version of a case.
pub fn ask(tx: &Tx, cases: &Cases, case: &str, revision: i64, key: &Key) -> Result<State> {
    tx.require("report:create")?;
    let work = cases.get(tx, case, Some(revision))?;
    if input::outcome(work.content.decision.disposition).is_none() {
        return Err(Error::invalid(
            "REPORT_DECISION_REQUIRED",
            "Registra primero una decisión. El informe cuenta qué se decidió y por qué.",
        ));
    }
    let owner = json!([tx.tenant()?, tx.principal_id()?, key.as_str()]);
    let report = format!("report_{}", &digest(&owner)[..32]);
    let request = Request::new(tx, &report, CASE, 1, "es-CO", parameters(&work))?;
    let state = state::create(tx, &request, key)?;
    bind(tx, &work, &report)?;
    Ok(state)
}

/// What a report is tied to: the case, its version and the digest of that version.
pub(crate) fn parameters(work: &Revision) -> Value {
    json!({"case_id": work.case_id, "revision": work.revision, "sha256": work.sha256})
}

/// Ties a report to its case. Asking again with the same key changes nothing.
pub(crate) fn bind(tx: &Tx, work: &Revision, report: &str) -> Result<()> {
    let added = tx.run(
        "INSERT INTO work_report VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
        (tx.tenant()?, &*work.case_id, work.revision, report, tx.now()),
    )?;
    if added > 0 {
        let event =
            Event::new("case.workflow.report_requested", "case:write", "case", &work.case_id)
                .reason("private_workflow")
                .meta("report_id", report)
                .meta("revision", work.revision)
                .meta("sha256", work.sha256.as_str());
        tx.audit(event)?;
    }
    Ok(())
}

/// The newest fifty reports of a case.
pub fn list(tx: &Tx, cases: &Cases, case: &str) -> Result<Vec<Listed>> {
    tx.require("report:read")?;
    cases.get(tx, case, None)?;
    newest(tx, case, 50)
}

/// Every report of a case that can still be opened, newest first.
pub fn every(tx: &Tx, case: &str) -> Result<Vec<Listed>> {
    tx.require("report:read")?;
    folder::visible(tx, case)?;
    newest(tx, case, -1)
}

/// Without a limit when it is negative.
fn newest(tx: &Tx, case: &str, limit: i64) -> Result<Vec<Listed>> {
    let rows = tx.all(
        "SELECT w.revision, r.payload_json FROM work_report w
         JOIN reports_report_request r ON r.report_id = w.report_id AND r.tenant_id = w.tenant_id
         WHERE w.tenant_id = ? AND w.case_id = ? AND NOT EXISTS
            (SELECT 1 FROM report_removal_member m WHERE m.report_id = w.report_id)
         ORDER BY w.requested_at DESC, w.report_id LIMIT ?",
        (tx.tenant()?, case, limit),
        |row| Ok((row.get(0)?, row.get::<_, String>(1)?)),
    )?;
    rows.into_iter()
        .map(|(revision, payload)| Ok(Listed { revision, state: state::read(&payload)?.0 }))
        .collect()
}

/// One report of a case.
pub fn get(tx: &Tx, cases: &Cases, case: &str, report: &str) -> Result<CaseReport> {
    tx.require("report:read")?;
    let bound = bound(tx, report)?.filter(|bound| bound.case_id == case).ok_or_else(|| {
        Error::missing("WORK_REPORT_NOT_FOUND", "Este caso no tiene ese informe.")
    })?;
    let work = cases.get(tx, case, Some(bound.revision))?;
    let (state, _) = state(tx, cases, report)?;
    Ok(CaseReport {
        tenant_id: work.tenant_id,
        case_id: work.case_id,
        revision: work.revision,
        work_sha256: work.sha256,
        state,
    })
}

/// A report by its identifier, with the exact request behind it.
pub fn state(tx: &Tx, cases: &Cases, report: &str) -> Result<(State, Request)> {
    tx.require("report:read")?;
    let found = state::load(tx, report)?;
    available(tx, report)?;
    if let Some(bound) = bound(tx, report)? {
        cases.get(tx, &bound.case_id, Some(bound.revision))?;
    }
    Ok(found)
}

pub(crate) fn bound(tx: &Tx, report: &str) -> Result<Option<Bound>> {
    tx.one(
        "SELECT case_id, revision, requested_at FROM work_report
         WHERE tenant_id = ? AND report_id = ?",
        (tx.tenant()?, report),
        |row| Ok(Bound { case_id: row.get(0)?, revision: row.get(1)?, requested_at: row.get(2)? }),
    )
}

/// Fails when the files of a report were removed, or are about to be.
pub(crate) fn available(tx: &Tx, report: &str) -> Result<()> {
    if tx.exists("SELECT 1 FROM report_removal_member WHERE report_id = ?", [report])? {
        return Err(Error::missing(
            "REPORT_CONTENT_REMOVED",
            "Los archivos de este informe se borraron al terminar su plazo.",
        ));
    }
    Ok(())
}

/// Who signs a report: the workspace by its name, or the person who asks for it when nobody
/// has named the workspace.
pub(crate) fn issuer(tx: &Tx, person: &str) -> Result<String> {
    let named = tx
        .value("SELECT display_name FROM identity_workspace WHERE tenant_id = ?", [tx.tenant()?])?;
    named.map_or_else(|| tx.name_of(person), Ok)
}

/// Records that someone opened a file of a report.
pub(crate) fn opened(tx: &Tx, report: &str) -> Result<()> {
    if let Some(bound) = bound(tx, report)? {
        let event =
            Event::new("case.workflow.report_accessed", "case:read", "case", &bound.case_id)
                .reason("private_workflow")
                .meta("report_id", report)
                .meta("revision", bound.revision);
        tx.audit(event)?;
    }
    Ok(())
}
