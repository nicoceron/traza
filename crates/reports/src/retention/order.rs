//! Ordering a removal. The order is kept for good and closes the report at once.

use serde_json::json;
use traza_cases::seal;
use traza_db::{Key, Tx};
use traza_kit::{Digest, Error, Identifier, Result, canon, canonical, digest};
use traza_web::Caller;

use super::{Removal, Retire, event, plan, reviewed};
use crate::shares;

/// Orders the removal of several reports of one case, all of them or none. Their files are
/// erased next.
pub fn retire(caller: &Caller, orders: &[(Identifier, Retire, Key)]) -> Result<Vec<Removal>> {
    let known = caller.read(|tx| {
        let known = orders
            .iter()
            .map(|(report, body, key)| asked(tx, key.as_str(), &command(report, body)));
        known.collect::<Result<Option<Vec<_>>>>()
    })?;
    if let Some(known) = known {
        return Ok(known);
    }
    // The files are read outside the transaction that writes, which checks the plan again.
    for (report, ..) in orders {
        reviewed(caller, report)?;
    }
    caller.write(|tx| orders.iter().map(|(id, body, key)| admit(tx, id, body, key)).collect())
}

/// Orders one removal exactly as it was reviewed, and closes the report for good.
fn admit(tx: &Tx, report: &str, body: &Retire, key: &Key) -> Result<Removal> {
    tx.require("case:lifecycle")?;
    let request = command(report, body);
    if let Some(known) = asked(tx, key.as_str(), &request)? {
        return Ok(known);
    }
    let plan = plan(tx, report)?;
    if *body.confirm_report_id != *report || plan.sha256 != body.plan_sha256 {
        return Err(Error::conflict(
            "REPORT_RETENTION_PLAN_CHANGED",
            "Algo cambió desde que viste qué se borra. Revísalo de nuevo antes de borrar.",
        ));
    }
    if let Some(blocker) = plan.blockers.first() {
        return Err(Error::invalid("REPORT_RETENTION_BLOCKED", blocker.label())
            .with("blockers", serde_json::to_value(&plan.blockers)?));
    }
    let removal: Removal = seal(&json!({
        "schema_version": "report-removal-admission/1",
        "plan": plan,
        "created_by": tx.principal_id()?,
        "created_at": tx.now(),
        "key_sha256": digest(&key.as_str()),
        "request_sha256": request,
        "reason": body.reason,
    }))?;
    keep(tx, &removal)?;
    let plan = &removal.plan;
    tx.audit(
        event("report_artifacts_removal_admitted", &plan.case_id)
            .meta("admission_sha256", removal.sha256.as_str())
            .meta("report_count", plan.family.len())
            .meta("artifact_count", plan.artifact_count)
            .meta("reason", &body.reason),
    )?;
    Ok(removal)
}

fn keep(tx: &Tx, removal: &Removal) -> Result<()> {
    let plan = &removal.plan;
    tx.run(
        "INSERT INTO report_removal_admission VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            removal.sha256.as_str(),
            tx.tenant()?,
            &*plan.case_id,
            &*plan.selected_report_id,
            &*removal.created_by,
            removal.key_sha256.as_str(),
            removal.request_sha256.as_str(),
            canonical(removal),
        ),
    )?;
    for member in &plan.family {
        tx.run(
            "INSERT INTO report_removal_member VALUES (?, ?)",
            (&*member.report_id, removal.sha256.as_str()),
        )?;
        shares::end(tx, &member.report_id)?;
    }
    Ok(())
}

/// The command behind a removal, as the earlier application identified it.
fn command(report: &str, body: &Retire) -> String {
    digest(&json!({"action": "report.retention", "report_id": report, "body": body}))
}

/// The removal that a key already ordered, for the person who did it.
fn asked(tx: &Tx, key: &str, request: &str) -> Result<Option<Removal>> {
    tx.require("case:lifecycle")?;
    let Some(known) = load(tx, "key_sha256", &digest(&key))? else { return Ok(None) };
    if *known.created_by != *tx.principal_id()? || *known.request_sha256 != *request {
        return Err(Error::conflict(
            "REPORT_REMOVAL_OPERATION_CONFLICT",
            "Esa clave ya se usó para borrar otra cosa.",
        ));
    }
    Ok(Some(known))
}

/// The removal behind a command whose answer got lost on the way.
pub fn operation(tx: &Tx, key: &str, request: &Digest) -> Result<Removal> {
    asked(tx, key, request)?.ok_or_else(|| {
        Error::missing("REPORT_REMOVAL_OPERATION_NOT_FOUND", "Ese borrado no quedó registrado.")
    })
}

/// Reads a removal and checks that its row says the same.
pub(super) fn load(tx: &Tx, column: &str, value: &str) -> Result<Option<Removal>> {
    let row = tx.one(
        &format!(
            "SELECT payload_json, sha256, tenant_id, case_id, selected_report_id, principal_id,
                key_sha256, request_sha256
             FROM report_removal_admission WHERE tenant_id = ? AND {column} = ?"
        ),
        (tx.tenant()?, value),
        |row| {
            let texts = (1..8).map(|index| row.get::<_, String>(index));
            Ok((row.get::<_, String>(0)?, texts.collect::<Result<Vec<_>, _>>()?))
        },
    )?;
    let Some((payload, texts)) = row else { return Ok(None) };
    let sealed = canon::verify_sealed(&payload, "sha256", &texts[0]).is_ok();
    let removal: Removal = serde_json::from_str(&payload).map_err(|_| broken())?;
    let plan = &removal.plan;
    let told = [
        removal.sha256.as_str(),
        &plan.tenant_id,
        &plan.case_id,
        &plan.selected_report_id,
        &removal.created_by,
        removal.key_sha256.as_str(),
        removal.request_sha256.as_str(),
    ];
    if sealed && texts.iter().eq(told) { Ok(Some(removal)) } else { Err(broken()) }
}

pub(super) fn broken() -> Error {
    Error::integrity("REPORT_REMOVAL_INTEGRITY", "El registro de este borrado está dañado.")
}
