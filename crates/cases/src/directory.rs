//! Records of the company directory kept in a case.
//!
//! A record is what a source published about a company, not proof of who the company is.

use std::collections::BTreeSet;

use serde_json::Value;
use traza_db::{Key, Tx};
use traza_kit::{Digest, Error, List, Note, Result, nit};

use crate::{
    Cases, Draft, policy,
    policy::Requirement,
    work::{
        AtRevision, Decision, Evidence, EvidenceKind, Execution, Identity, Kind, Outcome,
        Processing, Provenance, Review, Revision, ShortlistStatus, TaskStatus,
    },
};

/// Names of payload fields that hold a complete NIT, in the order they are trusted.
const NIT_FIELDS: [&str; 4] = ["tax_id", "nit", "nit_base", "identifier"];

/// Records a case may read again at once.
const RECORDS: usize = 10;

/// The complete NIT of a record, without its check digit. Many sources hide part of it.
pub fn tax_id(item: &Evidence) -> Option<String> {
    let fields = NIT_FIELDS.iter().filter_map(|field| item.text(field));
    fields.filter_map(nit::parse).map(|nit| nit.base).next()
}

/// The last three digits of the NIT, which stay visible when the source hides the rest.
pub fn ending(item: &Evidence) -> Option<String> {
    let hidden = item.text("identifier_masked").and_then(|text| text.strip_prefix("******"));
    let whole = || tax_id(item).and_then(|id| Some(id.get(id.len().checked_sub(3)?..)?.to_owned()));
    hidden.map(str::to_owned).or_else(whole)
}

/// Fails unless the record says which source published it and exactly what was read.
pub(crate) fn provenance(item: &Evidence) -> Result<()> {
    let every = |field: &str, valid: fn(&str) -> bool| {
        let list = item.payload.get(field).and_then(Value::as_array);
        list.is_some_and(|list| {
            !list.is_empty() && list.iter().all(|one| one.as_str().is_some_and(valid))
        })
    };
    let written = |field: &str| item.text(field).is_some_and(|text| !text.trim().is_empty());
    let bound = item.kind == EvidenceKind::Directory
        && item.text("candidate_id") == Some(item.source_identity.as_str())
        && item.text("revision_id") == Some(item.source_revision.as_str());
    if bound
        && written("name")
        && written("identifier_scheme")
        && every("source_ids", |id| !id.is_empty())
        && every("evidence_page_sha256", |page| Digest::new(page).is_ok())
    {
        return Ok(());
    }
    Err(Error::invalid(
        "IDENTITY_SOURCE_PROVENANCE_REQUIRED",
        "Ese registro no dice de qué fuente salió. Usa uno guardado desde el directorio.",
    ))
}

impl Cases {
    /// Saves a newer reading of the same directory records. When any of them changed, what
    /// people concluded from the older reading goes back to pending.
    pub fn capture_directory(
        &self,
        tx: &Tx,
        case: &str,
        body: &AtRevision,
        found: Vec<Evidence>,
        key: &Key,
    ) -> Result<Revision> {
        tx.require("case:write")?;
        let request = directory_request(case, body);
        if let Some(done) = self.operation(tx, key, &request)? {
            return Ok(done);
        }
        let prior = self.get(tx, case, None)?;
        crate::same_version(prior.revision, body.expected_revision)?;
        let draft = refreshed(&prior, found)?;
        self.append(tx, &prior, draft, key, &request)
    }
}

/// Digest that ties an idempotency key to reading these records again.
pub fn directory_request(case: &str, body: &AtRevision) -> String {
    crate::request_hash(&format!("directory:{case}"), body)
}

/// The directory records of a case whose companies can be read again.
pub fn records(work: &Revision) -> impl Iterator<Item = &Evidence> {
    let compares = matches!(work.kind, Kind::Relationship | Kind::Shortlist);
    work.evidence.iter().filter(move |item| compares && item.kind == EvidenceKind::Directory)
}

fn refreshed(prior: &Revision, found: Vec<Evidence>) -> Result<Draft> {
    let old: Vec<&Evidence> = records(prior).collect();
    let same = |item: &Evidence| {
        old.iter().find(|old| {
            old.evidence_id == item.evidence_id && old.source_identity == item.source_identity
        })
    };
    let ids: BTreeSet<&str> = found.iter().map(|item| item.evidence_id.as_str()).collect();
    let exact = (1..=RECORDS).contains(&old.len())
        && found.len() == old.len()
        && ids.len() == old.len()
        && found.iter().all(|item| same(item).is_some());
    if !exact {
        return Err(Error::invalid(
            "DIRECTORY_REFRESH_SCOPE_INVALID",
            "Solo se vuelven a leer los mismos registros que el caso ya tiene.",
        ));
    }
    found.iter().try_for_each(provenance)?;
    let changed = found.iter().any(|item| same(item).is_none_or(|old| *old != item));
    let mut draft = Draft::from(prior);
    if changed {
        restart(prior, &mut draft)?;
    }
    draft.evidence.retain(|item| item.kind != EvidenceKind::Directory);
    draft.evidence.extend(found);
    Ok(draft)
}

/// The company may no longer be the one people reviewed, so nothing concluded about it stands.
fn restart(prior: &Revision, draft: &mut Draft) -> Result<()> {
    let about_it =
        |item: &Evidence| matches!(item.kind, EvidenceKind::Screening | EvidenceKind::PrivateList);
    let removed: BTreeSet<String> = prior
        .evidence
        .iter()
        .filter(|item| about_it(item))
        .map(|i| i.evidence_id.to_string())
        .collect();
    draft.evidence.retain(|item| !about_it(item));
    draft.reopened = Some("DIRECTORY_OBSERVATION_CHANGED".into());
    draft.content.decision = Decision::default();
    // A review someone was asked for may cite a list answer that is gone. It opens again too.
    draft.escalations = true;
    let policy = policy::pinned(&prior.evidence)?;
    for check in draft.content.checks.as_mut_slice() {
        let rule = policy.as_ref().and_then(|policy| policy.rule(&check.check_id));
        let applies = rule.is_none_or(|rule| rule.requirement != Requirement::NotApplicable);
        check.review = Review::Unreviewed;
        check.identity = Identity::Unresolved;
        check.receipt = Note::default();
        check.execution = Execution::NotRequested;
        check.outcome = if applies { Outcome::NotChecked } else { Outcome::NotApplicable };
        check.evidence_ids = List::default();
        check.provenance = Provenance::Customer;
        check.processing = Processing::Inference;
        check.valid_until = None;
        check.rationale =
            Note::clip("La observación de identidad cambió; requiere nueva ejecución y revisión.");
    }
    for task in draft.content.tasks.as_mut_slice() {
        if task.evidence_ids.iter().any(|id| removed.contains(id.as_str())) {
            task.evidence_ids.retain(|id| !removed.contains(id.as_str()));
            task.status = TaskStatus::Open;
            task.receipt = Note::default();
        }
    }
    if let Some(list) = &mut draft.content.shortlist {
        list.status = ShortlistStatus::Draft;
        list.selected_id = None;
        for candidate in list.candidates.as_mut_slice() {
            candidate.identity = Identity::Observed;
            candidate.identity_receipt = Note::default();
        }
    }
    Ok(())
}
