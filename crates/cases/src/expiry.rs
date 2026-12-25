//! Approvals that reached their end date. The system records the lapse and asks for a new
//! decision; it never decides.

use chrono::NaiveDate;
use serde::Serialize;
use serde_json::json;
use traza_db::{Actor, Db, Event, Key, Tx};
use traza_kit::{Error, Kind, Note, Result, Text, digest, time};

use crate::{
    Cases, Draft, folder,
    work::{Decision, Disposition, Revision, Task},
};

/// The exact version whose approval lapsed.
#[derive(Debug, Clone, Serialize)]
struct Ticket {
    tenant_id: String,
    case_id: String,
    revision: i64,
    work_sha256: String,
    expires_on: NaiveDate,
}

/// What one pass did.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize)]
pub struct Pass {
    pub expired: u32,
    pub superseded: u32,
    pub blocked: u32,
}

fn due(tx: &Tx) -> Result<Vec<Ticket>> {
    tx.require("internal:decision_expiry")?;
    let rows = tx.all(
        &format!(
            "SELECT p.tenant_id, p.case_id, p.revision, p.work_sha256, p.decision_expires_on
             FROM review_queue_projection p JOIN cases_case c ON c.case_id = p.case_id
             WHERE p.review_state IN ('approved', 'conditionally_approved')
               AND p.decision_expires_on <= ? AND {}
               AND p.revision = (SELECT max(w.revision) FROM work_revision w
                 WHERE w.tenant_id = p.tenant_id AND w.case_id = p.case_id)
             ORDER BY p.tenant_id, p.case_id LIMIT 1000",
            folder::VISIBLE
        ),
        [tx.now().date().to_string()],
        |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, i64>(2)?,
                row.get::<_, String>(3)?,
                row.get::<_, String>(4)?,
            ))
        },
    )?;
    Ok(rows
        .into_iter()
        .filter_map(|(tenant_id, case_id, revision, work_sha256, end)| {
            let expires_on = end.parse().ok()?;
            Some(Ticket { tenant_id, case_id, revision, work_sha256, expires_on })
        })
        .collect())
}

fn task_id(ticket: &Ticket) -> Result<traza_kit::Identifier> {
    crate::short_id(
        "decision-expiry-",
        &json!([ticket.case_id, ticket.revision, ticket.work_sha256]),
    )
}

fn lapse(work: &Revision, ticket: &Ticket) -> Result<Draft> {
    let old = &work.content.decision;
    let conditional = old.disposition == Disposition::Conditional;
    let mut draft = Draft::from(work);
    draft.expiry = true;
    draft.reopened = Some("DECISION_EXPIRED".into());
    draft.content.decision = Decision {
        disposition: Disposition::Expired,
        rationale: Note::clip(format!(
            "La aprobación{} de la versión {} venció el {}. Hace falta una nueva decisión con evidencia vigente.",
            if conditional { " con condiciones" } else { "" },
            work.revision,
            time::date(ticket.expires_on)
        )),
        ..old.clone()
    };
    let title = format!(
        "Registrar una nueva decisión porque la anterior venció el {}",
        time::date(ticket.expires_on)
    );
    let mut task = Task::new(task_id(ticket)?, Text::clip(title), work.content.owner.clone());
    task.due_date = Some(ticket.expires_on);
    draft
        .content
        .tasks
        .try_push(task)
        .map_err(|_| Error::invalid("WORK_TASK_LIMIT", "El caso ya tiene el máximo de tareas."))?;
    Ok(draft)
}

impl Cases {
    /// Records every approval that lapsed. A case that refuses is noted once and the pass
    /// goes on.
    pub fn expire_decisions(&self, db: &Db) -> Result<Pass> {
        let actor = Actor::system("decision-expiry");
        let mut pass = Pass::default();
        for ticket in db.read(&actor, due)? {
            let actor = actor.within(&ticket.tenant_id);
            match db.write(&actor, |tx| self.expire(tx, &ticket)) {
                Ok(true) => pass.expired += 1,
                Ok(false) => pass.superseded += 1,
                Err(error) if matches!(error.kind(), Kind::Invalid | Kind::Validation) => {
                    db.write(&actor, |tx| blocked(tx, &ticket, error.code()))?;
                    pass.blocked += 1;
                }
                Err(error) => return Err(error),
            }
        }
        Ok(pass)
    }

    fn expire(&self, tx: &Tx, ticket: &Ticket) -> Result<bool> {
        let work = self.load(tx, &ticket.case_id, None)?;
        let decision = &work.content.decision;
        let current = work.revision == ticket.revision
            && *work.sha256 == *ticket.work_sha256
            && decision.lapsed(tx.now().date())
            && decision.expires_on == Some(ticket.expires_on);
        if !current {
            return Ok(false);
        }
        let key = Key::new(format!("decision-expiry:{}", digest(ticket)))?;
        let request = crate::request_hash(&format!("decision-expiry:{}", ticket.case_id), ticket);
        let next = self.append(tx, &work, lapse(&work, ticket)?, &key, &request)?;
        tx.audit(
            Event::new(
                "case.decision.expired",
                "internal:decision_expiry",
                "case",
                &ticket.case_id,
            )
            .reason("approval_validity_lapsed")
            .meta("expired_revision", work.revision)
            .meta("expired_sha256", &work.sha256)
            .meta("disposition", decision.disposition)
            .meta("decision_by", &work.decision_by)
            .meta("expires_on", ticket.expires_on)
            .meta("revision", next.revision)
            .meta("sha256", &next.sha256)
            .meta("task_id", task_id(ticket)?)
            .meta("task_owner", &next.content.owner),
        )?;
        Ok(true)
    }
}

/// Notes each distinct refusal of an exact version once.
fn blocked(tx: &Tx, ticket: &Ticket, code: &str) -> Result<()> {
    let known = tx.exists(
        "SELECT 1 FROM audit_audit_event WHERE tenant_scope = ? AND resource_type = 'case'
           AND resource_id = ? AND payload_json ->> '$.event.event_type' = 'case.decision.expiry_blocked'
           AND payload_json ->> '$.event.metadata.revision' = ?
           AND payload_json ->> '$.event.metadata.code' = ?",
        (&ticket.tenant_id, &ticket.case_id, ticket.revision, code),
    )?;
    if known {
        return Ok(());
    }
    tx.audit(
        Event::new(
            "case.decision.expiry_blocked",
            "internal:decision_expiry",
            "case",
            &ticket.case_id,
        )
        .reason("decision_expiry_blocked")
        .denied()
        .meta("revision", ticket.revision)
        .meta("sha256", &ticket.work_sha256)
        .meta("expires_on", ticket.expires_on)
        .meta("code", code),
    )?;
    Ok(())
}
