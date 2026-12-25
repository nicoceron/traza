//! What deleting a case would take. The plan answers that question and deletes nothing.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::{HashRef, Tx};
use traza_kit::{At, Result, choice};

use crate::lifecycle::{self, Access};

/// Reports whose files a plan lists one by one.
const REPORTS: usize = 200;

choice! {
    /// Why a case cannot be deleted yet.
    pub enum Blocker {
        Undated = "RETENTION_DEADLINE_NOT_SET" => "No tiene fecha. Sin una fecha se conserva siempre.",
        Early = "RETENTION_NOT_DUE" => "Todavía no llega la fecha hasta la que se conserva.",
        Held = "ACTIVE_HOLD" => "Tiene al menos una orden de conservar.",
        Open = "CASE_ACCESS_NOT_RESTRICTED" => "Sigue abierto. Antes hay que restringirlo.",
        TooManyReports = "REPORT_OBJECT_INVENTORY_TRUNCATED_REQUIRES_OWNER_EXPORT"
            => "Tiene más de 200 informes y sus archivos necesitan una revisión aparte.",
    }
}

/// What each table keeps about a case, in singular and plural.
const RECORDS: [(&str, &str, &str); 9] = [
    ("work_revision", "versión del caso", "versiones del caso"),
    ("cases_case_note", "nota", "notas"),
    ("cases_case_subject", "empresa o tema", "empresas o temas"),
    ("cases_opportunity_evidence", "compra guardada", "compras guardadas"),
    ("work_report", "informe", "informes"),
    ("document_state", "documento", "documentos"),
    ("kyb_request_state", "solicitud de información", "solicitudes de información"),
    ("kyb_submission", "respuesta recibida", "respuestas recibidas"),
    ("ownership_declaration_revision", "declaración de dueños", "declaraciones de dueños"),
];

const FOLLOW_UP: [&str; 4] = [
    "Tenant documents use their own hold-aware deletion workflow; other P03 retained objects still need a purge capability and deletion receipts",
    "P05 approved purge of immutable private evidence with minimal audit preservation",
    "Verify derived indexes, caches, backups and restore manifests",
    "Downloaded or externally copied artifacts cannot be recalled",
];

/// A file of a report that a deletion would have to include.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StoredFile {
    pub report_id: String,
    pub artifact_kind: String,
    pub object_key: String,
    pub sha256: String,
    pub size_bytes: i64,
    pub owner: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RetentionPlan {
    pub case_id: String,
    pub tenant_id: String,
    pub lifecycle_version: i64,
    pub generated_at: At,
    pub eligible_for_review: bool,
    pub blockers: Vec<Blocker>,
    pub managed_objects: Vec<StoredFile>,
    pub retained_record_counts: BTreeMap<String, i64>,
    pub required_follow_up: Vec<String>,
    pub physical_deletion_enabled: bool,
    pub sha256: String,
}

impl RetentionPlan {
    /// What Traza keeps about the case, in words, without what it does not have.
    pub fn kept(&self) -> impl Iterator<Item = String> {
        RECORDS.iter().filter_map(|(table, one, many)| {
            let count = *self.retained_record_counts.get(*table)?;
            (count > 0).then(|| traza_kit::fmt::count(count, one, many))
        })
    }
}

/// Checks whether a case could be deleted and lists what it holds. Needs `case:lifecycle`.
pub fn plan(tx: &Tx, case: &str) -> Result<RetentionPlan> {
    let value = lifecycle::get(tx, case)?;
    let tenant = tx.tenant()?;
    let (files, more_reports) = report_files(tx, case)?;
    let mut blockers = Vec::new();
    match value.retain_until {
        None => blockers.push(Blocker::Undated),
        Some(end) if end > tx.now() => blockers.push(Blocker::Early),
        Some(_) => {}
    }
    if value.held().next().is_some() {
        blockers.push(Blocker::Held);
    }
    if value.access == Access::Active {
        blockers.push(Blocker::Open);
    }
    if more_reports {
        blockers.push(Blocker::TooManyReports);
    }
    let mut counts = BTreeMap::new();
    for (table, _, _) in RECORDS {
        let sql = format!("SELECT count(*) FROM {table} WHERE tenant_id = ? AND case_id = ?");
        counts.insert(table, tx.count(&sql, (tenant, case))?);
    }
    crate::seal(&json!({
        "case_id": case,
        "tenant_id": tenant,
        "lifecycle_version": value.version,
        "generated_at": tx.now(),
        "eligible_for_review": blockers.is_empty(),
        "blockers": blockers,
        "managed_objects": files,
        "retained_record_counts": counts,
        "required_follow_up": FOLLOW_UP,
        "physical_deletion_enabled": false,
    }))
}

/// Files of the first reports of a case, and whether it has more.
fn report_files(tx: &Tx, case: &str) -> Result<(Vec<StoredFile>, bool)> {
    #[derive(Deserialize)]
    struct Report {
        report_id: String,
        result: Option<Finished>,
    }
    #[derive(Deserialize)]
    struct Finished {
        artifacts: Vec<Artifact>,
    }
    #[derive(Deserialize)]
    struct Artifact {
        kind: String,
        artifact_hash: HashRef,
        object: Object,
    }
    #[derive(Deserialize)]
    struct Object {
        key: String,
        size_bytes: i64,
    }
    let mut reports: Vec<Report> = tx.docs(
        "SELECT r.payload_json FROM reports_report_request r
         JOIN work_report w ON w.report_id = r.report_id AND w.tenant_id = r.tenant_id
         WHERE w.case_id = ? AND w.tenant_id = ? ORDER BY w.report_id LIMIT ?",
        (case, tx.tenant()?, REPORTS as i64 + 1),
    )?;
    let more = reports.len() > REPORTS;
    reports.truncate(REPORTS);
    let files = reports.into_iter().flat_map(|report| {
        let id = report.report_id;
        report.result.into_iter().flat_map(|done| done.artifacts).map(move |file| StoredFile {
            report_id: id.clone(),
            artifact_kind: file.kind,
            object_key: file.object.key,
            sha256: file.artifact_hash.hex_digest,
            size_bytes: file.object.size_bytes,
            owner: "P03".into(),
        })
    });
    Ok((files.collect(), more))
}
