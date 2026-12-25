//! What a request for help is about: a failure, a case or a report, exactly as they were when
//! somebody asked.

use serde::{Deserialize, Serialize};
use traza_cases::{Cases, folder};
use traza_db::Tx;
use traza_kit::{Error, Kind, Result};

use crate::feedback;

/// What the workspace itself remembers about the reference that somebody gave.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TraceBinding {
    pub trace_id: String,
    /// `workspace_record`, or `reported_only` when nothing was found.
    pub status: String,
    pub record_kinds: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CaseBinding {
    pub case_id: String,
    pub revision: Option<i64>,
    pub sha256: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FeedbackBinding {
    pub feedback_id: String,
    pub revision: i64,
    pub sha256: String,
}

/// Looks for a reference among what the workspace keeps.
pub fn trace(tx: &Tx, id: &str) -> Result<TraceBinding> {
    const PLACES: [(&str, &str); 3] = [
        ("usage_attempt", "SELECT 1 FROM usage_attempt WHERE tenant_id = ? AND trace_id = ?"),
        (
            "request_failure",
            "SELECT 1 FROM support_request_failure WHERE tenant_id = ? AND trace_id = ?",
        ),
        (
            "audit_event",
            "SELECT 1 FROM audit_audit_event
             WHERE tenant_scope = ? AND json_extract(payload_json, '$.trace_id') = ?",
        ),
    ];
    let mut record_kinds = Vec::new();
    for (kind, sql) in PLACES {
        if tx.exists(sql, (tx.tenant()?, id))? {
            record_kinds.push(kind.to_owned());
        }
    }
    let status = if record_kinds.is_empty() { "reported_only" } else { "workspace_record" };
    Ok(TraceBinding { trace_id: id.into(), status: status.into(), record_kinds })
}

/// The exact version of the case that the person was looking at.
pub fn case(tx: &Tx, cases: &Cases, id: &str) -> Result<CaseBinding> {
    tx.require("case:read")?;
    folder::visible(tx, id)?;
    let (revision, sha256) = match cases.get(tx, id, None) {
        Ok(work) => (Some(work.revision), Some(work.sha256.to_string())),
        Err(error) if error.kind() == Kind::NotFound => (None, None),
        Err(error) => return Err(error),
    };
    Ok(CaseBinding { case_id: id.into(), revision, sha256 })
}

/// The report as it stands, which has to be about the same case.
pub fn report(tx: &Tx, cases: &Cases, id: &str, case: Option<&str>) -> Result<FeedbackBinding> {
    let report = feedback::get(tx, cases, id, None)?;
    if case != Some(report.submission.case_id.as_str()) {
        return Err(Error::conflict("SUPPORT_FEEDBACK_MISMATCH", "Ese reporte es de otro caso."));
    }
    Ok(FeedbackBinding {
        feedback_id: report.feedback_id,
        revision: report.revision,
        sha256: report.sha256,
    })
}
