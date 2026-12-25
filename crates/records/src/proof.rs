//! Files that answer what a policy asks a person to check.
//!
//! Someone proposes a file of the case and another person accepts it. The acceptance counts
//! while the file can still be opened and the policy still asks for the same thing.

use chrono::TimeDelta;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_cases::{
    Cases, digest_of, folder, independent,
    policy::{self, Collection, PolicyCheck, Requirement},
    work::Revision,
};
use traza_db::{Event, Key, Tx};
use traza_kit::{At, Digest, Error, Identifier, Result, Str, choice, unchecked};

use crate::{
    chain::{self, Chained, stamp, unsealed},
    document::{self, Quarantine, Reason},
};

choice! {
    pub enum ProofState {
        Proposed = "proposed" => "Por revisar",
        Accepted = "accepted" => "Aceptado",
        Rejected = "rejected" => "No sirve",
        Withdrawn = "withdrawn" => "Retirado",
    }
}

/// One version of the answer to a check.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Proof {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub proof_id: Identifier,
    pub revision: i64,
    pub case_id: Identifier,
    pub check_id: Identifier,
    /// What the policy asked for, so that an acceptance never answers a different question.
    pub asked_sha256: Digest,
    pub document_id: Identifier,
    pub object_sha256: Digest,
    pub state: ProofState,
    pub rationale: Str<0, 2000>,
    pub proposed_by: Identifier,
    pub updated_by: String,
    pub updated_at: At,
    pub previous_sha256: Option<Digest>,
    pub sha256: Digest,
}

impl Chained for Proof {
    const TABLE: &'static str = "document_proof_revision";
    const ID: &'static str = "proof_id";
    const COLUMNS: &'static [(&'static str, &'static str)] = &[
        ("tenant_id", "$.tenant_id"),
        ("proof_id", "$.proof_id"),
        ("revision", "$.revision"),
        ("case_id", "$.case_id"),
        ("check_id", "$.check_id"),
        ("document_id", "$.document_id"),
        ("state", "$.state"),
        ("actor_id", "$.updated_by"),
        ("sha256", "$.sha256"),
    ];
    const LIMIT: usize = 32_768;

    fn missing() -> Error {
        Error::missing("DOCUMENT_PROOF_NOT_FOUND", "Ese soporte no existe o no tienes acceso.")
    }
    fn damaged() -> Error {
        Error::integrity(
            "DOCUMENT_PROOF_INTEGRITY_INVALID",
            "El historial guardado de este soporte no es válido.",
        )
    }
    fn too_large() -> Error {
        Error::invalid("DOCUMENT_PROOF_TOO_LARGE", "La razón es demasiado larga.")
    }
    stamp!();
}

/// A file offered as the answer to one check of the policy.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Propose {
    pub check_id: Identifier,
    pub document_id: Identifier,
    #[serde(default)]
    pub note: Str<0, 2000>,
}

/// Whether the file answers the check, and why.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Settle {
    pub expected_revision: i64,
    pub accepted: bool,
    pub rationale: Reason,
}
unchecked!(Propose, Settle);

/// The checks of a case that a person answers with a file.
pub fn asked(work: &Revision) -> Result<Vec<PolicyCheck>> {
    let policy = policy::pinned(&work.evidence)?;
    let rules = policy.iter().flat_map(|policy| policy.content.checks.iter());
    Ok(rules
        .filter(|rule| rule.collection == Collection::Manual)
        .filter(|rule| rule.requirement != Requirement::NotApplicable)
        .cloned()
        .collect())
}

fn question(rule: &PolicyCheck) -> Result<Digest> {
    digest_of(&json!([rule.check_id, rule.source_id, rule.label, rule.rationale]))
}

/// Every answer of a case in the order they were proposed, withdrawn ones included.
pub(crate) fn of_case(tx: &Tx, case: &str) -> Result<Vec<Proof>> {
    let mut found: Vec<Proof> = chain::newest(tx, Some(("case_id", case)), "", 2000)?.items;
    found.sort_by_key(|proof| proof.updated_at);
    Ok(found)
}

/// When the file that answers a check was accepted, if it still counts.
pub(crate) fn accepted(tx: &Tx, case: &str, rule: &PolicyCheck) -> Result<Option<At>> {
    let question = question(rule)?;
    let mut newest = None;
    for proof in of_case(tx, case)? {
        if proof.answers(rule, &question) && proof.state == ProofState::Accepted {
            let document = chain::load::<document::Document>(tx, &proof.document_id, None)?;
            if document.quarantine == Quarantine::Clean {
                newest = newest.max(Some(proof.updated_at));
            }
        }
    }
    Ok(newest)
}

impl Proof {
    fn answers(&self, rule: &PolicyCheck, question: &Digest) -> bool {
        self.check_id == rule.check_id && self.asked_sha256 == *question
    }

    /// Whether this answers `rule` as the policy asks for it today.
    pub(crate) fn current(&self, rule: &PolicyCheck) -> Result<bool> {
        Ok(self.answers(rule, &question(rule)?))
    }

    /// Until when the policy trusts an acceptance.
    pub(crate) fn lasts_until(&self, rule: &PolicyCheck) -> At {
        self.updated_at + TimeDelta::hours(rule.freshness_hours)
    }
}

fn open(tx: &Tx, case: &str, id: &str, permission: &str) -> Result<Proof> {
    tx.require(permission)?;
    let proof: Proof = chain::load(tx, id, None)?;
    folder::visible(tx, &proof.case_id)?;
    if *proof.case_id == *case { Ok(proof) } else { Err(Proof::missing()) }
}

fn event(verb: &str, permission: &str, proof: &Proof) -> Event {
    Event::new(&format!("document.proof_{verb}"), permission, "case", &proof.case_id)
        .reason("tenant_document")
        .meta("proof_id", &proof.proof_id)
        .meta("check_id", &proof.check_id)
        .meta("document_id", &proof.document_id)
        .meta("revision", proof.revision)
        .meta("sha256", &proof.sha256)
}

/// Offers a file of the case for one check of its policy.
pub fn propose(tx: &Tx, cases: &Cases, case: &str, body: &Propose, key: &Key) -> Result<()> {
    tx.require("case:write")?;
    tx.once_id(key, &format!("document.proof.propose:{case}"), body, || {
        let work = cases.get(tx, case, None)?;
        let rule = asked(&work)?.into_iter().find(|rule| rule.check_id == body.check_id);
        let rule = rule.ok_or_else(|| {
            Error::invalid(
                "DOCUMENT_PROOF_CHECK_INVALID",
                "La política del caso no pide un documento para esa verificación.",
            )
            .on("check_id")
        })?;
        let document = document::open_for(tx, &body.document_id, "case:write")?;
        if *document.case_id != *case {
            return Err(document::Document::missing());
        }
        document::usable(tx, &document)?;
        let asked_sha256 = question(&rule)?;
        let repeated = of_case(tx, case)?.iter().any(|proof| {
            let counts = match proof.state {
                ProofState::Proposed => true,
                // Once its time is over, someone may confirm the same file again.
                ProofState::Accepted => proof.lasts_until(&rule) > tx.now(),
                ProofState::Rejected | ProofState::Withdrawn => false,
            };
            counts
                && proof.answers(&rule, &asked_sha256)
                && proof.document_id == document.document_id
        });
        if repeated {
            return Err(Error::conflict(
                "DOCUMENT_PROOF_REPEATED",
                "Ese documento ya está propuesto para esta verificación.",
            )
            .on("document_id"));
        }
        let person = tx.principal_id()?;
        let proof = Proof {
            schema_version: "document-proof/1".into(),
            tenant_id: document.tenant_id,
            proof_id: traza_cases::ident(&tx.id("proof"))?,
            revision: 1,
            case_id: document.case_id,
            check_id: rule.check_id,
            asked_sha256,
            document_id: document.document_id,
            object_sha256: document.object.sha256,
            state: ProofState::Proposed,
            rationale: body.note.clone(),
            proposed_by: traza_cases::ident(person)?,
            updated_by: person.into(),
            updated_at: tx.now(),
            previous_sha256: None,
            sha256: unsealed()?,
        };
        let saved = chain::save(tx, &proof)?;
        tx.audit(event("proposed", "case:write", &saved))?;
        Ok(saved.proof_id.to_string())
    })?;
    Ok(())
}

fn changed() -> Error {
    Error::conflict(
        "DOCUMENT_PROOF_VERSION_CONFLICT",
        "Otra persona ya revisó este soporte. Míralo de nuevo.",
    )
}

fn move_to(
    tx: &Tx,
    prior: &Proof,
    state: ProofState,
    rationale: &str,
    permission: &str,
) -> Result<String> {
    let mut next = chain::next(tx, prior)?;
    next.state = state;
    next.rationale = Str::clip(rationale);
    let saved = chain::save(tx, &next)?;
    tx.audit(event(state.as_str(), permission, &saved))?;
    Ok(saved.proof_id.to_string())
}

/// Accepts or refuses a file. Whoever proposed it cannot accept it, and an accepted file can
/// be refused later.
pub fn settle(tx: &Tx, case: &str, id: &str, body: &Settle, key: &Key) -> Result<()> {
    tx.require("case:review")?;
    tx.once_id(key, &format!("document.proof.settle:{id}"), body, || {
        let prior = open(tx, case, id, "case:review")?;
        let open = match prior.state {
            ProofState::Proposed => true,
            ProofState::Accepted => !body.accepted,
            ProofState::Rejected | ProofState::Withdrawn => false,
        };
        if prior.revision != body.expected_revision || !open {
            return Err(changed());
        }
        if !body.accepted {
            return move_to(tx, &prior, ProofState::Rejected, &body.rationale, "case:review");
        }
        if tx.principal_id()? == &*prior.proposed_by {
            return Err(independent());
        }
        document::open_for(tx, &prior.document_id, "case:review")?.released()?;
        move_to(tx, &prior, ProofState::Accepted, &body.rationale, "case:review")
    })?;
    Ok(())
}

/// Takes back a file that nobody has reviewed yet.
pub fn withdraw(tx: &Tx, case: &str, id: &str, expected: i64, key: &Key) -> Result<()> {
    tx.require("case:write")?;
    tx.once_id(key, &format!("document.proof.withdraw:{id}"), &expected, || {
        let prior = open(tx, case, id, "case:write")?;
        if prior.revision != expected || prior.state != ProofState::Proposed {
            return Err(changed());
        }
        move_to(tx, &prior, ProofState::Withdrawn, &prior.rationale, "case:write")
    })?;
    Ok(())
}
