//! What someone did between two versions of a case, in a few words.

use traza_db::{Names, Tx};
use traza_kit::{At, Page, Result, text::excerpt, time};
use traza_web::{Html, html};

use super::words;
use crate::{
    Cases, WorkFilter,
    work::{Content, Disposition, EvidenceKind, Revision, TaskStatus, owner_changes},
};

/// One version and what it changed.
pub(super) struct Step {
    pub revision: i64,
    pub at: At,
    pub who: String,
    pub changes: Vec<String>,
}

impl Step {
    pub fn detail(&self) -> Option<Html> {
        let changes = &self.changes;
        (!changes.is_empty()).then(|| html! { @for change in changes { div { (change) } } })
    }
}

/// Versions of a case, newest first, each one compared with the one before.
pub(super) fn steps(
    tx: &Tx,
    cases: &Cases,
    case: &str,
    cursor: Option<&str>,
    limit: usize,
) -> Result<Page<Step>> {
    let filter = WorkFilter { case: Some(case.into()), ..WorkFilter::default() };
    let page = cases.revisions(tx, &filter, cursor, limit)?;
    let names = tx.names()?;
    let mut items = Vec::with_capacity(page.items.len());
    for (index, work) in page.items.iter().enumerate() {
        let before = match page.items.get(index + 1) {
            Some(before) => Some(before.clone()),
            None if work.revision > 1 => Some(cases.get(tx, case, Some(work.revision - 1))?),
            None => None,
        };
        items.push(Step {
            revision: work.revision,
            at: work.updated_at,
            who: names.of(&work.updated_by).to_owned(),
            changes: changes(&names, before.as_ref(), work),
        });
    }
    Ok(Page { items, next_cursor: page.next_cursor })
}

fn changes(names: &Names, before: Option<&Revision>, after: &Revision) -> Vec<String> {
    let Some(before) = before else { return vec!["Se abrió el caso".into()] };
    let (old, new) = (&before.content, &after.content);
    let mut list = Vec::new();
    let policy = old.scope.policy_version != new.scope.policy_version;
    if policy {
        list.push(format!("Se aplicó la política «{}»", new.scope.policy_name));
    } else if old.scope != new.scope {
        list.push("Cambió el alcance".into());
    }
    if old.tags != new.tags {
        list.push("Cambiaron las etiquetas".into());
    }
    let sources = evidence(before, after, &mut list);
    if !policy && !sources {
        checks(old, new, &mut list);
    }
    business(before, after, &mut list);
    tasks(old, new, &mut list);
    list.extend(owner_changes(Some(old), new).into_iter().map(|change| {
        let what = if change.scope == "case" { "El caso" } else { "Una tarea" };
        format!("{what} pasó de {} a {}", names.of(&change.before), names.of(&change.after))
    }));
    decision(old, new, &mut list);
    if list.is_empty() {
        let reason = after.reopened_reason.as_deref().map(words::reopened);
        list.push(reason.unwrap_or("Se guardó sin cambios").into());
    }
    list
}

/// Adds what was kept or read again. Says whether a source changed the checks by itself, as the
/// official lists do, or a new directory record that sends them all back to pending.
fn evidence(before: &Revision, after: &Revision, list: &mut Vec<String>) -> bool {
    let changed: Vec<_> = after
        .evidence
        .iter()
        .filter(|item| item.kind != EvidenceKind::Policy)
        .filter(|item| before.evidence(&item.evidence_id) != Some(item))
        .collect();
    let lists = changed.iter().any(|item| item.kind == EvidenceKind::Screening);
    if lists {
        list.push("Se consultaron las listas oficiales".into());
    }
    let mut moved = false;
    for item in changed.iter().filter(|item| item.kind != EvidenceKind::Screening) {
        let name = excerpt(&item.title(), 90);
        let known = before.evidence(&item.evidence_id).is_some();
        if known && item.kind == EvidenceKind::Directory {
            moved = true;
            list.push(format!("Cambió en el directorio el registro de {name}"));
        } else {
            list.push(format!("Se guardó evidencia de {name}"));
        }
    }
    lists || moved
}

fn checks(old: &Content, new: &Content, list: &mut Vec<String>) {
    for check in &new.checks {
        let label = excerpt(&check.label, 90);
        match old.find_check(&check.check_id) {
            None => list.push(format!("Se agregó la verificación {label}")),
            Some(was) if was.review != check.review => {
                list.push(format!("La revisión de {label} quedó «{}»", check.review.label()));
            }
            Some(was) if was != check => list.push(format!("Se actualizó {label}")),
            Some(_) => {}
        }
    }
}

/// Offers, suppliers, contracts and relationships.
fn business(before: &Revision, after: &Revision, list: &mut Vec<String>) {
    let (old, new) = (&before.content, &after.content);
    for item in &new.commercial_assessments {
        if !old.commercial_assessments.contains(item) {
            list.push(format!("Se evaluó {} con una cita", excerpt(&item.requirement, 90)));
        }
    }
    if new.renewal_reviews.iter().any(|item| !old.renewal_reviews.contains(item)) {
        list.push("Se revisó un contrato que termina".into());
    }
    if let (Some(was), Some(deal)) = (&old.qualification, &new.qualification) {
        if was.status != deal.status {
            list.push(format!("La etapa quedó en «{}»", deal.status.label()));
        } else if was != deal {
            list.push("Se actualizó el plan".into());
        }
    }
    if let (Some(was), Some(shortlist)) = (&old.shortlist, &new.shortlist) {
        for candidate in &shortlist.candidates {
            if !was.candidates.contains(candidate) {
                let name = after.evidence(&candidate.evidence_id).map(|item| item.title());
                list.push(format!("Se actualizó {}", name.as_deref().unwrap_or("un proveedor")));
            }
        }
        if was.status != shortlist.status {
            list.push(format!("La comparación quedó en «{}»", shortlist.status.label()));
        }
    }
    for item in &new.relationship_assertions {
        let was =
            old.relationship_assertions.iter().find(|was| was.assertion_id == item.assertion_id);
        match was {
            None => list.push("Se registró una relación".into()),
            Some(was) if was.review != item.review => {
                list.push(format!("Una relación quedó «{}»", item.review.label()));
            }
            Some(was) if was != item => list.push("Se corrigió una relación".into()),
            Some(_) => {}
        }
    }
}

fn tasks(old: &Content, new: &Content, list: &mut Vec<String>) {
    for task in &new.tasks {
        let title = excerpt(&task.title, 90);
        let closed = task.status != TaskStatus::Open;
        match old.task(&task.task_id) {
            None => list.push(format!("Nueva tarea «{title}»")),
            Some(was) if closed && was.status != task.status => {
                list.push(format!("Tarea {} «{title}»", task.status.label().to_lowercase()));
            }
            Some(_) => {}
        }
    }
}

fn decision(old: &Content, new: &Content, list: &mut Vec<String>) {
    let (was, now) = (&old.decision, &new.decision);
    if was == now {
        return;
    }
    list.push(match now.disposition {
        Disposition::Pending if was.disposition == Disposition::Pending => return,
        Disposition::Pending => "La decisión volvió a quedar pendiente".into(),
        Disposition::Expired => words::reopened("DECISION_EXPIRED").into(),
        other if other.approval() && now.expires_on.is_some() => {
            let end = now.expires_on.map(time::date).unwrap_or_default();
            format!("La decisión quedó «{}» hasta el {end}", other.label())
        }
        other => format!("La decisión quedó «{}»", other.label()),
    });
}
