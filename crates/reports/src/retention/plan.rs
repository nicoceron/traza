//! What removing a report would take, checked record by record and file by file.

use std::collections::BTreeSet;

use serde_json::{Value, json};
use traza_cases::{digest_of, ident, lifecycle, seal};
use traza_db::Tx;
use traza_kit::{Digest, Error, Result};
use traza_web::{App, Caller};

use super::{Blocker, Member, Plan};
use crate::{
    covered,
    files::{self, Files},
    issued::{self, CASE, COVERED, FileKind},
};

/// Copies that leave together with their original.
const COPIES: usize = 20;
/// Bytes that one removal may erase.
const BYTES: u64 = 100_000_000;

/// What removing a report would take today. An original goes with the copies that are left. A
/// copy goes alone.
pub fn plan(tx: &Tx, report: &str) -> Result<Plan> {
    tx.require("case:lifecycle")?;
    let bound = issued::bound(tx, report)?.ok_or_else(|| {
        Error::missing("REPORT_RETENTION_NOT_FOUND", "Ese informe no existe en tu espacio.")
    })?;
    let case = lifecycle::get(tx, &bound.case_id)?;
    issued::available(tx, report)?;
    let mut ids: BTreeSet<_> = copies(tx, report)?.into_iter().collect();
    if ids.len() > COPIES {
        return Err(too_much());
    }
    ids.insert(report.to_owned());
    let family = ids.iter().map(|id| member(tx, &bound.case_id, id)).collect::<Result<Vec<_>>>()?;
    let files = || family.iter().flat_map(|member| &member.artifacts);
    let bytes = files().map(|file| file.object.size_bytes).sum::<u64>();
    if bytes > BYTES {
        return Err(too_much());
    }
    let chosen = family.iter().find(|member| *member.report_id == *report);
    seal(&json!({
        "schema_version": "report-retention-plan/1",
        "tenant_id": tx.tenant()?,
        "principal_id": tx.principal_id()?,
        "case_id": bound.case_id,
        "selected_report_id": report,
        "lifecycle_version": case.version,
        "retain_until": case.retain_until,
        "shares_sha256": links(tx, &bound.case_id)?,
        "holds_sha256": holds(tx, &bound.case_id)?,
        "artifact_count": files().count(),
        "artifact_bytes": bytes,
        "parent_preserved": chosen.is_some_and(|member| member.parent_report_id.is_some()),
        "blockers": Blocker::all(&case, tx.now()),
        "family": family,
    }))
}

/// Copies of a report that still have files. One that never came out, or that was already
/// removed, leaves nothing to erase and does not hold its original.
fn copies(tx: &Tx, report: &str) -> Result<Vec<String>> {
    tx.values(
        "SELECT d.report_id FROM report_derivative d
         JOIN reports_report_request r ON r.report_id = d.report_id
         WHERE d.tenant_id = ? AND d.parent_report_id = ? AND r.status <> 'failed'
           AND NOT EXISTS (SELECT 1 FROM report_removal_member m WHERE m.report_id = d.report_id)
         ORDER BY d.report_id LIMIT ?",
        (tx.tenant()?, report, COPIES as i64 + 1),
    )
}

/// One report of a plan, after checking that its records tell the same story.
fn member(tx: &Tx, case: &str, report: &str) -> Result<Member> {
    let (state, request) = issued::state::load(tx, report)?;
    let bound = issued::bound(tx, report)?.filter(|bound| bound.case_id == case);
    let bound = bound.ok_or_else(damaged)?;
    let code = state.template_code.as_str();
    if state.template_version != 1 || ![CASE, COVERED].contains(&code) {
        return Err(Error::invalid(
            "REPORT_RETENTION_UNSUPPORTED",
            "Traza no conoce el formato de este informe, así que no puede borrar sus archivos.",
        ));
    }
    let result = state.result.filter(|_| state.status.done()).ok_or_else(|| {
        Error::invalid(
            "REPORT_RETENTION_UNFINISHED",
            "Este informe todavía no tiene archivos. Si se está preparando, espera unos minutos.",
        )
    })?;
    let work: Option<String> = tx.value(
        "SELECT sha256 FROM work_revision WHERE tenant_id = ? AND case_id = ? AND revision = ?",
        (tx.tenant()?, case, bound.revision),
    )?;
    let work = work.ok_or_else(damaged)?;
    let mut asked = json!({"case_id": case, "revision": bound.revision, "sha256": work});
    let copy = if code == COVERED { Some(covered::receipt(tx, report)?) } else { None };
    if let Some(copy) = &copy {
        asked["derivative_sha256"] = copy.sha256.as_str().into();
    }
    let kinds: BTreeSet<_> = result.artifacts.iter().map(|file| file.kind.as_str()).collect();
    let input = result.file(FileKind::Input).map(|file| &file.artifact_hash);
    let whole = request.parameters == asked
        && result.report_id == report
        && input == Some(&result.input_hash)
        && result.artifacts.len() == FileKind::ALL.len()
        && kinds.len() == FileKind::ALL.len();
    if !whole {
        return Err(damaged());
    }
    Ok(Member {
        report_id: ident(report)?,
        report_version: state.version,
        report_state_sha256: stored(tx, report)?,
        request_sha256: digest_of(&request)?,
        case_revision: bound.revision,
        work_sha256: Digest::new(work).map_err(Error::internal)?,
        derivative_sha256: copy.as_ref().map(|copy| copy.sha256.clone()),
        parent_report_id: copy.map(|copy| copy.parent.report_id),
        artifacts: result.artifacts,
    })
}

/// Digest of a report as it is stored, with the request behind it.
fn stored(tx: &Tx, report: &str) -> Result<Digest> {
    let payload: Option<Value> = tx.doc(
        "SELECT payload_json FROM reports_report_request WHERE tenant_id = ? AND report_id = ?",
        (tx.tenant()?, report),
    )?;
    digest_of(&payload.ok_or_else(damaged)?)
}

/// Digest of every link to the reports of a case.
fn links(tx: &Tx, case: &str) -> Result<Digest> {
    let rows = tx.all(
        "SELECT share_id, report_id, payload_json, revoked_at FROM lifecycle_report_share
         WHERE tenant_id = ? AND case_id = ? ORDER BY share_id",
        (tx.tenant()?, case),
        |row| {
            Ok(json!({
                "share_id": row.get::<_, String>(0)?,
                "report_id": row.get::<_, String>(1)?,
                "payload_json": row.get::<_, String>(2)?,
                "revoked_at": row.get::<_, Option<String>>(3)?,
            }))
        },
    )?;
    digest_of(&rows)
}

/// Digest of every order to keep a case that nobody has lifted.
fn holds(tx: &Tx, case: &str) -> Result<Digest> {
    let rows = tx.all(
        "SELECT hold_id, payload_json FROM lifecycle_hold
         WHERE tenant_id = ? AND case_id = ? AND released_at IS NULL ORDER BY hold_id",
        (tx.tenant()?, case),
        |row| {
            Ok(json!({
                "hold_id": row.get::<_, String>(0)?,
                "payload_json": row.get::<_, String>(1)?,
            }))
        },
    )?;
    digest_of(&rows)
}

/// Checks that the files of a plan are on disk, exactly as they were issued. A removal that
/// found something else would leave a receipt that is not true.
fn intact(app: &App, plan: &Plan) -> Result<()> {
    let store = Files::new(&app.cfg.data);
    for member in &plan.family {
        for file in &member.artifacts {
            let own = files::key(&member.report_id, file.kind.as_str(), &file.object.sha256);
            if file.object.key != own || file.object.sha256 != file.artifact_hash {
                return Err(Error::integrity(
                    "REPORT_PURGE_OBJECT_BINDING",
                    "El registro de los archivos de este informe está dañado. No se borró nada.",
                ));
            }
            store.open(&file.object).map_err(|error| {
                tracing::warn!(%error, report = %member.report_id, "a report to remove is not whole");
                Error::integrity(
                    "REPORT_PURGE_INVENTORY",
                    format!(
                        "El archivo «{}» del informe de la versión {} falta o está dañado, así que no se borró nada. Pide a quien administra la instalación que lo recupere del respaldo.",
                        file.kind.label(),
                        member.case_revision
                    ),
                )
            })?;
        }
    }
    Ok(())
}

/// What a person sees before removing a report, once its files were checked.
pub fn reviewed(caller: &Caller, report: &str) -> Result<Plan> {
    let plan = caller.read(|tx| plan(tx, report))?;
    intact(&caller.app, &plan)?;
    Ok(plan)
}

fn too_much() -> Error {
    Error::invalid(
        "REPORT_RETENTION_CAPACITY",
        "Este informe tiene demasiadas copias para borrarlas de una vez. Borra primero algunas copias y después el informe.",
    )
}

fn damaged() -> Error {
    Error::integrity(
        "REPORT_RETENTION_BINDING",
        "Los registros de este informe no coinciden entre sí. No se borró nada.",
    )
}
