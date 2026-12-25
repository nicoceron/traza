//! Reads the companies of a case again in the directories they were chosen from.
//!
//! If a directory now says something else about one of them, what the team concluded about the
//! old description no longer holds and goes back to pending.

use std::collections::BTreeSet;

use serde_json::Value;
use traza_cases::{
    Cases, Draft, policy, request_hash, same_version,
    work::{
        AtRevision, Content, Decision, Evidence, EvidenceKind, Identity, Kind, Outcome,
        ReviewCheck, Revision, ShortlistStatus, TaskStatus,
    },
};
use traza_db::{Key, Tx};
use traza_kit::{Error, Identifier, Note, Result};
use traza_source::capability;
use traza_web::Caller;

use super::{known, published};
use crate::portal::renamed;

/// Fields that describe the reading and not the company.
const READING: [&str; 8] = [
    "revision_id",
    "observed_at",
    "source_years",
    "source_revision_ids",
    "evidence_page_sha256",
    "evidence_truncated",
    "observation_count",
    "match_method",
];

fn scope(message: &'static str) -> Error {
    Error::invalid("DIRECTORY_REFRESH_SCOPE_INVALID", message)
}

/// Companies of a case that came from a directory.
fn chosen(work: &Revision) -> Result<Vec<&Evidence>> {
    let chosen: Vec<&Evidence> =
        work.evidence.iter().filter(|item| item.kind == EvidenceKind::Directory).collect();
    let fits = matches!(work.kind, Kind::Relationship | Kind::Shortlist);
    if fits && (1..=10).contains(&chosen.len()) {
        return Ok(chosen);
    }
    Err(scope("Este caso no tiene empresas elegidas en un directorio."))
}

/// `workflows.directory`
pub async fn refresh(
    caller: &Caller,
    case: &str,
    body: &AtRevision,
    key: &Key,
) -> Result<Revision> {
    let cases = caller.get::<Cases>();
    let request = request_hash(&format!("directory:{case}"), body);
    let (done, prior) = caller.read(|tx| {
        tx.require("entity:read")?;
        tx.require("case:write")?;
        Ok((cases.operation(tx, key, &request)?, cases.get(tx, case, None)?))
    })?;
    if let Some(done) = done {
        return Ok(done);
    }
    same_version(prior.revision, body.expected_revision)?;
    let chosen = chosen(&prior)?;
    capability::require(&caller.app, capability::DIRECTORY)?;
    let mut found = Vec::with_capacity(chosen.len());
    for old in chosen {
        let company = known::read_again(&caller.app, &old.source_identity).await;
        let company =
            company.map_err(|error| renamed(error, "COMPANY_DIRECTORY_DISABLED", "DIRECTORY"))?;
        found.push(published::evidence(&company)?);
    }
    capability::require(&caller.app, capability::DIRECTORY)?;
    caller.write(|tx| capture(tx, cases, case, body, found, key, &request))
}

fn capture(
    tx: &Tx,
    cases: &Cases,
    case: &str,
    body: &AtRevision,
    found: Vec<Evidence>,
    key: &Key,
    request: &str,
) -> Result<Revision> {
    tx.require("case:write")?;
    if let Some(done) = cases.operation(tx, key, request)? {
        return Ok(done);
    }
    let prior = cases.get(tx, case, None)?;
    same_version(prior.revision, body.expected_revision)?;
    let old = chosen(&prior)?;
    let same_company = |new: &Evidence| {
        old.iter().any(|old| {
            old.evidence_id == new.evidence_id && old.source_identity == new.source_identity
        })
    };
    if found.len() != old.len() || !found.iter().all(same_company) {
        return Err(scope("El directorio devolvió una empresa distinta de la elegida."));
    }
    let changed = found
        .iter()
        .any(|new| prior.evidence(&new.evidence_id).is_none_or(|old| differs(old, new)));
    let mut draft = Draft::from(&prior);
    if changed {
        reopen(&mut draft.content, &prior, &drop_answers(&mut draft.evidence))?;
        draft.reopened = Some("DIRECTORY_OBSERVATION_CHANGED".into());
    }
    for item in found {
        draft.keep(item);
    }
    cases.append(tx, &prior, draft, key, request)
}

/// Whether the directory says something else about the company, whatever edition it says it in.
/// The previous application kept fewer fields, and one that it never kept is not a change.
fn differs(old: &Evidence, new: &Evidence) -> bool {
    let whole = old.payload.contains_key("tax_id");
    let counts = |name: &str| !READING.contains(&name) && (whole || old.payload.contains_key(name));
    let said = |item: &Evidence| -> Vec<(String, Value)> {
        let fields = item.payload.iter().filter(|(name, _)| counts(name));
        fields.map(|(name, value)| (name.clone(), value.clone())).collect()
    };
    said(old) != said(new)
}

/// Takes out what the lists answered about the old description.
fn drop_answers(evidence: &mut Vec<Evidence>) -> BTreeSet<Identifier> {
    let answers =
        |item: &Evidence| matches!(item.kind, EvidenceKind::Screening | EvidenceKind::PrivateList);
    let gone = evidence.iter().filter(|item| answers(item));
    let gone = gone.map(|item| item.evidence_id.clone()).collect();
    evidence.retain(|item| !answers(item));
    gone
}

/// Sends back to pending everything that rested on the old description.
fn reopen(content: &mut Content, prior: &Revision, gone: &BTreeSet<Identifier>) -> Result<()> {
    let policy = policy::pinned(&prior.evidence)?;
    let applies = |id: &str| {
        policy
            .as_ref()
            .and_then(|policy| policy.rule(id))
            .is_none_or(|rule| rule.requirement != policy::Requirement::NotApplicable)
    };
    content.decision = Decision::default();
    for check in content.checks.as_mut_slice() {
        let mut next =
            ReviewCheck::new(check.check_id.clone(), check.label.clone(), check.required);
        if !applies(&check.check_id) {
            next.outcome = Outcome::NotApplicable;
        }
        next.rationale =
            Note::clip("La observación de identidad cambió; requiere nueva ejecución y revisión.");
        *check = next;
    }
    for task in content.tasks.as_mut_slice() {
        if task.evidence_ids.iter().any(|id| gone.contains(id)) {
            task.evidence_ids.retain(|id| !gone.contains(id));
            task.status = TaskStatus::Open;
            task.receipt = Note::default();
        }
    }
    if let Some(shortlist) = &mut content.shortlist {
        shortlist.status = ShortlistStatus::Draft;
        shortlist.selected_id = None;
        for candidate in shortlist.candidates.as_mut_slice() {
            candidate.identity = Identity::Observed;
            candidate.identity_receipt = Note::default();
        }
    }
    Ok(())
}
