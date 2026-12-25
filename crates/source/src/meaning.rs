//! What people concluded about the meaning of the data each source publishes.

use std::collections::BTreeSet;

use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::{Event, Key, Tx, sealed};
use traza_kit::{
    At, Check, CheckRef, Digest, Error, List, Page, Result, Rule, Str, choice, digest, rule,
};

use crate::{
    contract::Contract,
    decision::differs,
    record::{self, Sealed},
};

const RECEIPTS: &str = "source_operation_receipt";

/// Every decision repeats how far it reaches.
pub const REACH: &str = "Decisión sobre el contenido exacto de este contrato. No aprueba la \
                         fuente completa, no habilita flujos de cliente y una muestra no \
                         demuestra cobertura universal.";

choice! {
    pub enum Verdict {
        Approve = "approve" => "Aprobar",
        Reject = "reject" => "Rechazar",
    }
}

choice! {
    /// What someone looked at before deciding.
    pub enum Facet {
        Crosswalk = "crosswalk" => "Correspondencia entre códigos",
        Grain = "grain" => "Qué es cada fila",
        Partition = "partition" => "Cómo se divide",
        TimeBasis = "time_basis" => "Periodo",
        Unit = "unit" => "Unidad de cada campo",
        Universe = "universe" => "A quién cubre",
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Review {
    pub schema_version: String,
    pub mapping_id: String,
    pub revision: i64,
    pub decision: Verdict,
    /// Content that was reviewed. Any other content needs its own review.
    pub contract_sha256: String,
    pub rationale: String,
    pub evidence_checked: Vec<Facet>,
    pub affected_capabilities: Vec<String>,
    pub scope_statement: String,
    pub decided_by: String,
    pub decided_by_tenant: String,
    pub decided_at: At,
    pub previous_sha256: Option<String>,
    pub sha256: String,
}

choice! {
    /// Where the review of a contract stands.
    pub enum Standing {
        Undecided = "undecided" => "Sin revisar",
        Approved = "approved" => "Aprobado",
        Rejected = "rejected" => "Rechazado",
        Stale = "stale" => "Cambió después de revisarse",
    }
}

impl Standing {
    pub fn of(contract: &Contract, review: Option<&Review>) -> Self {
        match review {
            None => Self::Undecided,
            Some(review) if review.contract_sha256 != contract.contract_sha256 => Self::Stale,
            Some(review) if review.decision == Verdict::Approve => Self::Approved,
            Some(_) => Self::Rejected,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Decide {
    pub mapping_id: CheckRef,
    pub contract_sha256: Digest,
    #[serde(default)]
    pub expected_revision: Option<i64>,
    pub decision: Verdict,
    pub rationale: Str<10, 2000>,
    pub evidence_checked: List<Facet, 6>,
}

impl Check for Decide {
    fn check(&self) -> Result<(), Rule> {
        let distinct: BTreeSet<&Facet> = self.evidence_checked.iter().collect();
        rule!(!distinct.is_empty(), "MEANING_FACET_REQUIRED", "evidence_checked");
        rule!(
            distinct.len() == self.evidence_checked.len(),
            "MEANING_FACET_DUPLICATE",
            "evidence_checked"
        );
        Ok(())
    }
}

impl Decide {
    /// Digest that ties the command to its key. The order of what was checked does not matter.
    pub fn request(&self) -> String {
        let mut body = json!(self);
        body["evidence_checked"] = json!(self.checked());
        digest(&json!({"action": "meaning", "body": body}))
    }

    fn checked(&self) -> Vec<Facet> {
        let mut facets = self.evidence_checked.to_vec();
        facets.sort_by_key(|facet| facet.as_str());
        facets
    }
}

fn damaged() -> Error {
    Error::integrity(
        "MEANING_DECISION_INVALID",
        "Una revisión guardada de este significado cambió después de guardarse.",
    )
}

const ROW: &str = "SELECT d.payload_json, d.sha256, json_object(
        'mapping_id', d.mapping_id, 'revision', d.revision, 'decision', d.decision,
        'contract_sha256', d.contract_sha256, 'decided_by', d.actor_id,
        'decided_by_tenant', d.actor_tenant_id,
        'previous_sha256', (SELECT p.sha256 FROM source_meaning_decision p
            WHERE p.mapping_id = d.mapping_id AND p.revision = d.revision - 1))
    FROM source_meaning_decision d";

fn open(rows: &[Sealed]) -> Result<Vec<Review>> {
    rows.iter().map(|row| row.open().ok_or_else(damaged)).collect()
}

/// The newest review of every contract. Reading one that was altered fails, so a source never
/// opens because someone edited a rejection.
pub(crate) fn current(tx: &Tx) -> Result<Vec<Review>> {
    open(&tx.all(
        &format!(
            "{ROW} WHERE d.revision = (SELECT MAX(x.revision) FROM source_meaning_decision x
                WHERE x.mapping_id = d.mapping_id) ORDER BY d.mapping_id"
        ),
        [],
        Sealed::from_row,
    )?)
}

/// Rejections that keep a source closed. They hold even if the contract changes later, until
/// someone approves the content of today.
pub(crate) fn blocking<'a>(reviews: &'a [Review], id: &str) -> Vec<&'a Review> {
    reviews
        .iter()
        .filter(|review| {
            review.decision == Verdict::Reject
                && review.affected_capabilities.iter().any(|affected| affected == id)
        })
        .collect()
}

/// Reviews that reached one source, newest first.
pub(crate) fn about(tx: &Tx, id: &str, limit: usize) -> Result<Vec<Review>> {
    open(&tx.all(
        &format!(
            "{ROW} WHERE EXISTS (
                SELECT 1 FROM json_each(d.payload_json, '$.affected_capabilities') a
                WHERE a.value = ?1)
             ORDER BY d.decided_key DESC, d.revision DESC LIMIT ?2"
        ),
        (id, limit as i64),
        Sealed::from_row,
    )?)
}

/// The newest review of one contract, or one exact earlier one.
pub(crate) fn latest(tx: &Tx, mapping: &str, revision: Option<i64>) -> Result<Option<Review>> {
    let row = tx.one(
        &format!(
            "{ROW} WHERE d.mapping_id = ?1 AND (?2 IS NULL OR d.revision = ?2)
             ORDER BY d.revision DESC LIMIT 1"
        ),
        (mapping, revision),
        Sealed::from_row,
    )?;
    row.map(|row| row.open().ok_or_else(damaged)).transpose()
}

/// Reviews of one contract, newest first.
pub fn history(tx: &Tx, mapping: &str, before: Option<i64>, limit: usize) -> Result<Page<Review>> {
    tx.require("semantics:review")?;
    let items = open(&tx.all(
        &format!(
            "{ROW} WHERE d.mapping_id = ?1 AND (?2 IS NULL OR d.revision < ?2)
             ORDER BY d.revision DESC LIMIT ?3"
        ),
        (mapping, before, limit as i64 + 1),
        Sealed::from_row,
    )?)?;
    Ok(record::page(items, limit, |last| last.revision.to_string()))
}

/// The review a command with this key already produced.
pub fn replay(tx: &Tx, key: &str, request: &str) -> Result<Option<Review>> {
    match record::receipt(tx, RECEIPTS, key, request, differs)? {
        Some((_, mapping, revision)) => latest(tx, &mapping, Some(revision)),
        None => Ok(None),
    }
}

/// Approves or rejects the exact content of today. A rejection closes every source that uses
/// the contract from the next read on.
pub fn decide(tx: &Tx, body: &Decide, contract: &Contract, key: &Key) -> Result<Review> {
    tx.require("semantics:review")?;
    let request = body.request();
    if let Some(done) = replay(tx, key.as_str(), &request)? {
        return Ok(done);
    }
    if contract.mapping_id != *body.mapping_id {
        return Err(Error::invalid(
            "MEANING_CONTRACT_MISMATCH",
            "La decisión no corresponde a este significado.",
        ));
    }
    if contract.contract_sha256 != *body.contract_sha256 {
        return Err(Error::conflict(
            "MEANING_CONTRACT_CHANGED",
            "Este significado cambió después de que lo abriste. Léelo de nuevo antes de decidir.",
        ));
    }
    let current = latest(tx, &body.mapping_id, None)?;
    if body.expected_revision != current.as_ref().map(|review| review.revision) {
        return Err(Error::conflict(
            "MEANING_VERSION_CONFLICT",
            "Alguien más revisó este significado. Ábrelo de nuevo antes de decidir.",
        ));
    }
    let same = |review: &Review| {
        review.decision == body.decision && review.contract_sha256 == *body.contract_sha256
    };
    if current.as_ref().is_some_and(same) {
        return Err(Error::invalid("MEANING_DECISION_UNCHANGED", "Esa ya es la decisión vigente."));
    }
    let review = save(tx, body, contract, current.as_ref())?;
    record::remember(tx, RECEIPTS, key, &request, ("meaning", &body.mapping_id, review.revision))?;
    tx.audit(
        Event::new(
            &format!("source_meaning.{}", body.decision),
            "semantics:review",
            "source_meaning_contract",
            &digest(&review.mapping_id)[..40],
        )
        .reason("platform_source_operation")
        .meta("mapping_id", &review.mapping_id)
        .meta("revision", review.revision)
        .meta("contract_sha256", &review.contract_sha256)
        .meta("sha256", &review.sha256),
    )?;
    Ok(review)
}

fn save(tx: &Tx, body: &Decide, contract: &Contract, current: Option<&Review>) -> Result<Review> {
    let mut affected = contract.used_by.clone();
    affected.sort();
    let mut review = Review {
        schema_version: "meaning-decision/1".into(),
        mapping_id: body.mapping_id.to_string(),
        revision: current.map_or(1, |review| review.revision + 1),
        decision: body.decision,
        contract_sha256: body.contract_sha256.to_string(),
        rationale: body.rationale.to_string(),
        evidence_checked: body.checked(),
        affected_capabilities: affected,
        scope_statement: REACH.into(),
        decided_by: tx.principal_id()?.into(),
        decided_by_tenant: tx.tenant()?.into(),
        decided_at: tx.now(),
        previous_sha256: current.map(|review| review.sha256.clone()),
        sha256: String::new(),
    };
    let (payload, sha256) = sealed(&review, "sha256")?;
    review.sha256 = sha256;
    tx.run(
        "INSERT INTO source_meaning_decision VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            &review.mapping_id,
            review.revision,
            review.decision,
            &review.contract_sha256,
            &review.decided_by,
            &review.decided_by_tenant,
            review.decided_at,
            &review.sha256,
            payload,
        ),
    )?;
    Ok(review)
}
