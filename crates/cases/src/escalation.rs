//! Hands one verification to another reviewer and keeps exactly what they were asked.

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_db::{Event, Key, Tx};
use traza_kit::{
    At, Check, Digest, Error, Identifier, List, Note, Result, Rule, Str, Text, choice, digest,
    rule, unchecked,
};

use crate::{
    Cases, Draft,
    policy::{self, Policy},
    work::{
        Content, Decision, Evidence, EvidenceKind, Kind, Review, ReviewCheck, Revision, Task,
        TaskStatus,
    },
};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Exhibit {
    pub evidence_id: Identifier,
    pub sha256: Digest,
    pub source_identity: Text,
    pub source_revision: Text,
}

/// What the reviewer was asked to look at, by digest.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Basis {
    pub case_id: Identifier,
    pub revision: i64,
    pub work_sha256: Digest,
    pub check_id: Identifier,
    pub check_sha256: Digest,
    pub material_sha256: Digest,
    pub policy_id: Identifier,
    pub policy_revision: i64,
    pub policy_sha256: Digest,
    pub evidence: List<Exhibit, 40>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Resolution {
    pub reviewed_revision: i64,
    pub reviewed_sha256: Digest,
    pub actor: Identifier,
    pub recorded_at: At,
    pub review: Review,
    pub rationale: Str<10, 4000>,
    pub receipt: Str<1, 4000>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Escalation {
    pub schema_version: String,
    pub requested_by: Identifier,
    pub requested_at: At,
    pub reason: Str<10, 4000>,
    pub basis: Basis,
    pub assignment_sha256: Digest,
    #[serde(default)]
    pub routing_reason: Note,
    #[serde(default)]
    pub material_changed: bool,
    #[serde(default)]
    pub superseded_by: Option<Identifier>,
    #[serde(default)]
    pub resolution: Option<Resolution>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RequestEscalation {
    pub expected_revision: i64,
    pub expected_sha256: Digest,
    pub check_id: Identifier,
    pub check_sha256: Digest,
    pub assignee: Identifier,
    pub due_date: NaiveDate,
    pub reason: Str<10, 4000>,
}
unchecked!(RequestEscalation);

choice! {
    pub enum EscalationAction {
        Reassign = "reassign" => "Pasar a otra persona",
        Rebase = "rebase" => "Actualizar lo que se revisa",
        Resolve = "resolve" => "Resolver",
        Cancel = "cancel" => "Cancelar",
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ChangeEscalation {
    pub expected_revision: i64,
    pub expected_sha256: Digest,
    pub action: EscalationAction,
    pub reason: Str<10, 4000>,
    #[serde(default)]
    pub assignee: Option<Identifier>,
    #[serde(default)]
    pub due_date: Option<NaiveDate>,
    #[serde(default)]
    pub review: Option<Review>,
    #[serde(default)]
    pub receipt: Note,
}

impl Check for ChangeEscalation {
    fn check(&self) -> Result<(), Rule> {
        let routed = self.assignee.is_some() && self.due_date.is_some();
        let unrouted = self.assignee.is_none() && self.due_date.is_none();
        if self.action == EscalationAction::Reassign {
            rule!(routed, "ESCALATION_ASSIGNMENT_REQUIRED", "assignee");
        } else {
            rule!(unrouted, "ESCALATION_ASSIGNMENT_NOT_APPLICABLE", "assignee");
        }
        if self.action == EscalationAction::Resolve {
            let decided = matches!(
                self.review,
                Some(Review::Accepted | Review::RejectedMatch | Review::NeedsInformation)
            );
            rule!(decided && !self.receipt.is_empty(), "ESCALATION_REVIEW_REQUIRED", "review");
        } else {
            rule!(
                self.review.is_none() && self.receipt.is_empty(),
                "ESCALATION_REVIEW_NOT_APPLICABLE",
                "review"
            );
        }
        Ok(())
    }
}

struct Parts<'a> {
    policy: Policy,
    check: &'a ReviewCheck,
    evidence: Vec<&'a Evidence>,
}

fn parts<'a>(content: &'a Content, evidence: &'a [Evidence], check: &str) -> Option<Parts<'a>> {
    let policy = policy::pinned(evidence).ok()??;
    let check = content.find_check(check)?;
    let subjects = evidence.iter().filter(|item| item.kind == EvidenceKind::Directory).count();
    if subjects != 1 || policy.rule(&check.check_id).is_none() {
        return None;
    }
    let known = |id: &Identifier| evidence.iter().any(|item| item.evidence_id == *id);
    if !check.evidence_ids.iter().all(known) {
        return None;
    }
    let mut linked: Vec<_> = evidence
        .iter()
        .filter(|item| {
            matches!(item.kind, EvidenceKind::Directory | EvidenceKind::Policy)
                || check.evidence_ids.contains(&item.evidence_id)
        })
        .collect();
    linked.sort_by(|a, b| a.evidence_id.cmp(&b.evidence_id));
    Some(Parts { policy, check, evidence: linked })
}

/// Digest of what a reviewer would look at. The person's own conclusion does not count.
fn material(content: &Content, evidence: &[Evidence], check: &str) -> Option<String> {
    let parts = parts(content, evidence, check)?;
    let mut bare = serde_json::to_value(parts.check).ok()?;
    if let Value::Object(fields) = &mut bare {
        for name in ["review", "rationale", "receipt"] {
            fields.remove(name);
        }
    }
    Some(digest(&json!({
        "scope": content.scope,
        "policy": [json!(parts.policy.policy_id), json!(parts.policy.revision), json!(parts.policy.sha256)],
        "check": bare,
        "evidence": parts.evidence,
    })))
}

fn basis(work: &Revision, check: &str) -> Result<Basis> {
    let refused = || {
        Error::invalid(
            "ESCALATION_POLICY_CHECK_REQUIRED",
            "Solo se le pide a otra persona una verificación que esté en la política del caso.",
        )
    };
    let parts = parts(&work.content, &work.evidence, check)
        .filter(|_| work.kind == Kind::Relationship)
        .ok_or_else(refused)?;
    let material = material(&work.content, &work.evidence, check).ok_or_else(refused)?;
    let evidence = parts
        .evidence
        .iter()
        .map(|item| Exhibit {
            evidence_id: item.evidence_id.clone(),
            sha256: item.sha256.clone(),
            source_identity: item.source_identity.clone(),
            source_revision: item.source_revision.clone(),
        })
        .collect();
    Ok(Basis {
        case_id: work.case_id.clone(),
        revision: work.revision,
        work_sha256: work.sha256.clone(),
        check_id: parts.check.check_id.clone(),
        check_sha256: crate::digest_of(parts.check)?,
        material_sha256: Digest::new(material).map_err(Error::internal)?,
        policy_id: parts.policy.policy_id.clone(),
        policy_revision: parts.policy.revision,
        policy_sha256: parts.policy.sha256.clone(),
        evidence: List::new(evidence).map_err(Error::internal)?,
    })
}

fn use_command(message: &'static str) -> Error {
    Error::invalid("ESCALATION_COMMAND_REQUIRED", message)
}

/// Escalated tasks only change through their own command.
pub(crate) fn guard_tasks(prior: Option<&Revision>, content: &Content) -> Result<()> {
    let managed: Vec<&Task> = prior
        .iter()
        .flat_map(|work| work.content.tasks.iter())
        .filter(|task| task.escalation.is_some())
        .collect();
    let kept = managed.iter().all(|task| content.task(&task.task_id) == Some(*task));
    let known = content
        .tasks
        .iter()
        .filter(|task| task.escalation.is_some())
        .all(|task| managed.iter().any(|old| old.task_id == task.task_id));
    if kept && known {
        return Ok(());
    }
    Err(use_command(
        "Esa tarea es una revisión que se le pidió a alguien. Cámbiala desde la verificación.",
    ))
}

/// A general edit cannot settle something a reviewer was asked to decide.
pub(crate) fn guard_edit(prior: &Revision, content: &Content) -> Result<()> {
    guard_tasks(Some(prior), content)?;
    let escalated = |filter: &dyn Fn(&Task, &Escalation) -> bool, id: &Identifier| {
        prior.content.tasks.iter().any(|task| {
            task.escalation.as_ref().is_some_and(|escalation| {
                escalation.basis.check_id == *id && filter(task, escalation)
            })
        })
    };
    for check in &content.checks {
        let old = prior.content.find_check(&check.check_id);
        let active = escalated(&|task, _| task.status == TaskStatus::Open, &check.check_id);
        if check.review == Review::Escalated && Some(check) != old && !active {
            return Err(use_command("Para pedir una revisión, elige a la persona que la hará."));
        }
        let controlled = escalated(
            &|task, escalation| {
                task.status != TaskStatus::Cancelled && escalation.superseded_by.is_none()
            },
            &check.check_id,
        );
        if let (true, Some(old)) = (controlled, old)
            && (check.review, &check.rationale, &check.receipt)
                != (old.review, &old.rationale, &old.receipt)
        {
            return Err(use_command("La persona asignada debe resolver esta revisión."));
        }
    }
    Ok(())
}

/// Reopens escalated reviews when what they looked at changed. Returns whether any did.
pub(crate) fn reopen(prior: Option<&Revision>, draft: &mut Draft) -> Result<bool> {
    let Some(prior) = prior else { return Ok(false) };
    let lost =
        prior.content.tasks.iter().filter(|task| task.escalation.is_some()).any(|old| {
            draft.content.task(&old.task_id).is_none_or(|task| task.escalation.is_none())
        });
    if lost {
        return Err(use_command(
            "Una revisión que se le pidió a alguien no se puede quitar. Cancélala.",
        ));
    }
    let mut stale = Vec::new();
    for (index, task) in draft.content.tasks.iter().enumerate() {
        let Some(escalation) = &task.escalation else { continue };
        if task.status == TaskStatus::Cancelled || escalation.superseded_by.is_some() {
            continue;
        }
        let now = material(&draft.content, &draft.evidence, &escalation.basis.check_id);
        if now.as_deref() != Some(escalation.basis.material_sha256.as_str()) {
            stale.push((index, escalation.basis.check_id.clone()));
        }
    }
    let mut reopened = false;
    for (index, check_id) in stale {
        let task = &mut draft.content.tasks.as_mut_slice()[index];
        let was_open = task.status == TaskStatus::Open;
        task.status = TaskStatus::Open;
        if let Some(escalation) = &mut task.escalation {
            reopened |= !was_open || !escalation.material_changed;
            escalation.material_changed = true;
        }
        for check in draft.content.checks.as_mut_slice() {
            if check.check_id == check_id {
                check.review = Review::Unreviewed;
            }
        }
    }
    if reopened {
        draft.content.decision = Decision::default();
    }
    Ok(reopened)
}

impl Cases {
    fn escalation_head(&self, tx: &Tx, case: &str, revision: i64, sha: &str) -> Result<Revision> {
        let work = self.get(tx, case, None)?;
        if work.revision == revision && *work.sha256 == *sha {
            return Ok(work);
        }
        Err(Error::conflict("ESCALATION_WORK_CHANGED", "El caso cambió. Ábrelo de nuevo."))
    }

    /// Another active person who may review this case.
    fn reviewer(&self, tx: &Tx, person: &Identifier, requester: &str) -> Result<Digest> {
        let member = crate::member(tx, person).ok().filter(|member| {
            **person != *requester
                && ["case:read", "case:write", "case:review"].iter().all(|p| member.0.can(p))
        });
        member.map(|(_, digest)| digest).ok_or_else(|| {
            Error::invalid(
                "ESCALATION_REVIEWER_UNAVAILABLE",
                "Elige a otra persona activa que pueda revisar casos.",
            )
        })
    }

    fn keep_escalation(
        &self,
        tx: &Tx,
        prior: &Revision,
        content: Content,
        (verb, task): (&str, &str),
        key: &Key,
        request: String,
    ) -> Result<Revision> {
        let mut draft = Draft::from(prior);
        if content.checks != prior.content.checks {
            draft.reopened = Some("CHECK_REVIEW_ESCALATION_CHANGED".into());
        }
        draft.content = content;
        draft.escalations = true;
        let work = self.append(tx, prior, draft, key, &request)?;
        tx.audit(
            Event::new(
                &format!("case.review.escalation.{verb}"),
                "case:write",
                "case",
                &prior.case_id,
            )
            .reason("private_workflow")
            .meta("task_id", task)
            .meta("revision", work.revision)
            .meta("sha256", &work.sha256)
            .meta("previous_sha256", &prior.sha256),
        )?;
        Ok(work)
    }

    pub fn escalate(
        &self,
        tx: &Tx,
        case: &str,
        body: &RequestEscalation,
        key: &Key,
    ) -> Result<Revision> {
        tx.require("case:write")?;
        let request = crate::request_hash(&format!("escalation.request:{case}"), body);
        if let Some(done) = self.operation(tx, key, &request)? {
            return Ok(done);
        }
        let prior =
            self.escalation_head(tx, case, body.expected_revision, &body.expected_sha256)?;
        let basis = basis(&prior, &body.check_id)?;
        if basis.check_sha256 != body.check_sha256 {
            return Err(Error::conflict(
                "ESCALATION_CHECK_CHANGED",
                "La verificación cambió. Ábrela de nuevo.",
            ));
        }
        let asked = |task: &Task| {
            task.escalation.as_ref().is_some_and(|e| e.basis.check_id == body.check_id)
        };
        if prior.content.open_tasks().any(asked) {
            return Err(Error::conflict(
                "ESCALATION_ALREADY_OPEN",
                "Esta verificación ya tiene una revisión abierta.",
            ));
        }
        let requester = tx.principal_id()?;
        let assignment = self.reviewer(tx, &body.assignee, requester)?;
        let id = crate::short_id("review-", &json!([tx.tenant()?, requester, key.as_str()]))?;
        let mut content = prior.content.clone();
        content.decision = Decision::default();
        for task in content.tasks.as_mut_slice() {
            if asked(task)
                && task.status == TaskStatus::Done
                && let Some(escalation) = &mut task.escalation
                && escalation.superseded_by.is_none()
            {
                escalation.superseded_by = Some(id.clone());
            }
        }
        let mut title = String::new();
        for check in content.checks.as_mut_slice() {
            if check.check_id == body.check_id {
                check.review = Review::Escalated;
                check.rationale = Note::clip(&*body.reason);
                title = format!("Revisión escalada: {}", check.label);
            }
        }
        let mut task = Task::new(id.clone(), Text::clip(title), body.assignee.clone());
        task.due_date = Some(body.due_date);
        task.escalation = Some(Escalation {
            schema_version: "review-escalation/1".into(),
            requested_by: crate::ident(requester)?,
            requested_at: tx.now(),
            reason: body.reason.clone(),
            basis,
            assignment_sha256: assignment,
            routing_reason: Note::default(),
            material_changed: false,
            superseded_by: None,
            resolution: None,
        });
        content.tasks.try_push(task).map_err(crate::full("tareas"))?;
        self.keep_escalation(tx, &prior, content, ("requested", &id), key, request)
    }

    pub fn change_escalation(
        &self,
        tx: &Tx,
        case: &str,
        task_id: &str,
        body: &ChangeEscalation,
        key: &Key,
    ) -> Result<Revision> {
        tx.require("case:write")?;
        let request = crate::request_hash(&format!("escalation.change:{case}:{task_id}"), body);
        if let Some(done) = self.operation(tx, key, &request)? {
            return Ok(done);
        }
        let prior =
            self.escalation_head(tx, case, body.expected_revision, &body.expected_sha256)?;
        let mut content = prior.content.clone();
        let index = content
            .tasks
            .iter()
            .position(|task| {
                *task.task_id == *task_id
                    && task.status == TaskStatus::Open
                    && task.escalation.is_some()
            })
            .ok_or_else(|| {
                Error::conflict("ESCALATION_TASK_NOT_OPEN", "Esa revisión ya no está abierta.")
            })?;
        let mut task = content.tasks[index].clone();
        let Some(mut escalation) = task.escalation.take() else {
            return Err(Error::internal("escalation vanished"));
        };
        let anchor = escalation.basis.clone();
        let asked = self.get(tx, case, Some(anchor.revision))?;
        if basis(&asked, &anchor.check_id)? != anchor {
            return Err(Error::integrity(
                "ESCALATION_INTEGRITY",
                "Lo que se pidió revisar no coincide con el registro del caso.",
            ));
        }
        escalation.routing_reason = Note::clip(&*body.reason);
        let mut verdict: Option<(Review, Option<&str>, Option<&Note>)> = None;
        match body.action {
            EscalationAction::Cancel => {
                task.status = TaskStatus::Cancelled;
                task.receipt = Note::clip(&*body.reason);
                let pending = content
                    .find_check(&anchor.check_id)
                    .is_some_and(|check| check.review == Review::Escalated);
                if pending {
                    verdict = Some((Review::Unreviewed, None, None));
                }
            }
            EscalationAction::Reassign => {
                let assignee = body.assignee.as_ref().ok_or_else(|| Error::internal("assignee"))?;
                escalation.assignment_sha256 =
                    self.reviewer(tx, assignee, &escalation.requested_by)?;
                task.owner = assignee.clone();
                task.due_date = body.due_date;
            }
            EscalationAction::Rebase => {
                if !escalation.material_changed {
                    return Err(Error::conflict(
                        "ESCALATION_REBASE_NOT_REQUIRED",
                        "Lo que se revisa no ha cambiado.",
                    ));
                }
                escalation.assignment_sha256 =
                    self.reviewer(tx, &task.owner, &escalation.requested_by)?;
                escalation.basis = basis(&prior, &anchor.check_id)?;
                escalation.material_changed = false;
                escalation.resolution = None;
                task.receipt = Note::default();
                verdict = Some((Review::Escalated, Some(&body.reason), None));
            }
            EscalationAction::Resolve => {
                tx.require("case:review")?;
                let person = tx.principal_id()?;
                if *task.owner != *person {
                    return Err(Error::forbidden(
                        "ESCALATION_ASSIGNEE_REQUIRED",
                        "Solo la persona asignada puede resolver esta revisión.",
                    ));
                }
                self.reviewer(tx, &task.owner, &escalation.requested_by)?;
                let now = material(&content, &prior.evidence, &anchor.check_id);
                if escalation.material_changed
                    || now.as_deref() != Some(anchor.material_sha256.as_str())
                {
                    return Err(Error::conflict(
                        "ESCALATION_REBASE_REQUIRED",
                        "Lo que se revisa cambió. Actualízalo antes de resolver.",
                    ));
                }
                let review = body.review.unwrap_or(Review::NeedsInformation);
                escalation.resolution = Some(Resolution {
                    reviewed_revision: prior.revision,
                    reviewed_sha256: prior.sha256.clone(),
                    actor: crate::ident(person)?,
                    recorded_at: tx.now(),
                    review,
                    rationale: body.reason.clone(),
                    receipt: Str::clip(&*body.receipt),
                });
                task.status = TaskStatus::Done;
                task.receipt = body.receipt.clone();
                verdict = Some((review, Some(&body.reason), Some(&body.receipt)));
            }
        }
        task.escalation = Some(escalation);
        content.tasks.as_mut_slice()[index] = task;
        if let Some((review, rationale, receipt)) = verdict {
            for check in content.checks.as_mut_slice() {
                if check.check_id == anchor.check_id {
                    check.review = review;
                    if let Some(rationale) = rationale {
                        check.rationale = Note::clip(rationale);
                    }
                    if let Some(receipt) = receipt {
                        check.receipt = receipt.clone();
                    }
                }
            }
        }
        if content.checks != prior.content.checks {
            content.decision = Decision::default();
        }
        self.keep_escalation(tx, &prior, content, (body.action.as_str(), task_id), key, request)
    }
}
