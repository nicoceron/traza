//! Official sanction lists a case can be checked against.

use serde_json::{Value, json};
use traza_kit::{Error, Identifier, List, Note, Result, Text};

use crate::{
    Cases, Draft, policy,
    policy::Requirement,
    work::{
        Decision, Evidence, EvidenceKind, Execution, Kind, Outcome, Processing, Provenance,
        ReviewCheck, Revision, Task,
    },
};

/// Lists Traza reads on its own and a new policy starts with.
pub const LISTS: [&str; 2] = ["OFAC_SDN", "UN_SECURITY_COUNCIL"];

/// Every list about companies that a policy may leave to Traza.
pub const READERS: [&str; 9] = [
    LISTS[0],
    LISTS[1],
    "EU_FINANCIAL_SANCTIONS",
    "WORLD_BANK_DEBARRED",
    "CO_FISCAL_RESPONSIBILITY",
    "CO_SECOP2_FINES",
    "CO_SECOP1_FINES",
    "CO_SIC_FINES",
    "CO_INVIMA_FINES",
];

/// Name people know a source by.
pub fn source_name(id: &str) -> &str {
    // Saved answers also say whose they are, as in `company…:OFAC_SDN`.
    match id.rsplit(':').next().unwrap_or(id) {
        "OFAC_SDN" => "Lista OFAC SDN",
        "UN_SECURITY_COUNCIL" => "Lista del Consejo de Seguridad de la ONU",
        "EU_FINANCIAL_SANCTIONS" => "Sanciones financieras de la Unión Europea",
        "WORLD_BANK_DEBARRED" => "Inhabilitados por el Banco Mundial",
        "CO_FISCAL_RESPONSIBILITY" => "Responsables fiscales, Contraloría",
        "CO_DISCIPLINARY_SIRI" => "Sanciones disciplinarias, Procuraduría",
        "CO_SECOP2_FINES" => "Multas y sanciones en SECOP II",
        "CO_SECOP1_FINES" => "Multas y sanciones en SECOP I",
        "CO_SIC_FINES" => "Multas de protección al consumidor, SIC",
        "CO_INVIMA_FINES" => "Sanciones sanitarias, INVIMA",
        other => other,
    }
}

/// How the answer of a source reads as a check.
pub(crate) fn reading(status: &str) -> (Execution, Outcome) {
    match status {
        "matched" => (Execution::Succeeded, Outcome::Candidate),
        "no_name_candidate" => (Execution::Succeeded, Outcome::NoMatch),
        "partial" => (Execution::Partial, Outcome::Candidate),
        _ => (Execution::Failed, Outcome::Unavailable),
    }
}

fn answer(item: &Evidence) -> Result<(&str, &str, &Value)> {
    let check = item.payload.get("check").unwrap_or(&Value::Null);
    match (check["source_id"].as_str(), check["status"].as_str()) {
        (Some(source), Some(status)) => Ok((source, status, check)),
        _ => Err(Error::internal("screening evidence without its answer")),
    }
}

impl Cases {
    /// Turns new list answers into checks. A changed answer reopens the decision and leaves
    /// a task; an identical one keeps the review a person already did.
    pub fn compose_screening(&self, prior: &Revision, found: Vec<Evidence>) -> Result<Draft> {
        if prior.kind != Kind::Relationship
            || found.is_empty()
            || found.iter().any(|item| item.kind != EvidenceKind::Screening)
        {
            return Err(Error::invalid(
                "WORK_SCREENING_SCOPE_INVALID",
                "Las listas se consultan desde el caso de una contraparte.",
            ));
        }
        let policy = policy::pinned(&prior.evidence)?;
        let mut draft = Draft::from(prior);
        let mut changed = false;
        for item in &found {
            let (source, status, check) = answer(item)?;
            let id = format!("source-{source}");
            let rule = policy.as_ref().and_then(|policy| policy.rule(&id));
            if policy.is_some()
                && rule.is_none_or(|rule| rule.requirement == Requirement::NotApplicable)
            {
                continue;
            }
            let old = prior.evidence(&item.evidence_id);
            // A new edition of a list that says the same keeps what a person concluded.
            let same = old.is_some_and(|old| {
                answer(old).is_ok_and(|(_, was, kept)| {
                    was == status && kept["candidates"] == check["candidates"]
                })
            });
            changed |= !same;
            let before = draft.content.find_check(&id).cloned();
            let (execution, outcome) = reading(status);
            let proven = check["evidence"].as_array().is_some_and(|proof| !proof.is_empty());
            let mut next = ReviewCheck::new(
                crate::ident(&id)?,
                Text::clip(rule.map_or_else(|| source_name(source), |rule| &rule.label)),
                before.as_ref().is_some_and(|check| check.required),
            );
            next.execution = execution;
            next.outcome = outcome;
            next.processing = Processing::Calculated;
            next.provenance = if proven { Provenance::Official } else { Provenance::Customer };
            next.evidence_ids =
                List::new(vec![item.evidence_id.clone()]).map_err(Error::internal)?;
            if let Some(before) = before
                && same
                && *before.evidence_ids == [item.evidence_id.clone()]
            {
                next = before;
            }
            draft.content.checks.retain(|check| check.check_id != *id);
            draft.content.checks.try_push(next).map_err(crate::full("verificaciones"))?;
            if let (false, Some(old)) = (same, old) {
                let task = change_task(&draft, item, old, source, status)?;
                if draft.content.task(&task.task_id).is_none() {
                    draft.content.tasks.try_push(task).map_err(crate::full("tareas"))?;
                }
            }
        }
        if changed {
            draft.content.decision = Decision::default();
            draft.reopened = Some("SOURCE_EVIDENCE_CHANGED".into());
        }
        for item in found {
            draft.keep(item);
        }
        Ok(draft)
    }
}

fn change_task(
    draft: &Draft,
    item: &Evidence,
    old: &Evidence,
    source: &str,
    status: &str,
) -> Result<Task> {
    let id: Identifier = crate::short_id(
        "change-",
        &json!([item.evidence_id, old.source_revision, item.source_revision, status]),
    )?;
    let title = Text::clip(format!("Revisar cambio en {}", source_name(source)));
    let mut task = Task::new(id, title, draft.content.owner.clone());
    task.evidence_ids = List::new(vec![item.evidence_id.clone()]).map_err(Error::internal)?;
    task.receipt = Note::default();
    Ok(task)
}
