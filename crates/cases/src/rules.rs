//! Rules every version of a case must respect, whatever command produced it.

use std::collections::{BTreeSet, HashMap};

use traza_db::Tx;
use traza_kit::{Check, Error, Result, digest};

use crate::{
    Cases, Draft,
    buyer::{Channel, OpportunityEvidence},
    policy::{self, Collection, Policy, PolicyCheck, Requirement},
    screening,
    work::{
        Alternatives, Content, Disposition, Evidence, EvidenceKind, Execution, Kind, Outcome,
        ReviewCheck, Revision, ShortlistStatus, approval_gaps, compare_quotes,
    },
};

/// Longest review history that is walked to find who prepared a case.
const MAX_HISTORY: i64 = 1000;

fn refuse(code: &'static str, message: &'static str) -> Error {
    Error::invalid(code, message)
}

/// Digest of what a reviewer judges. Notes, routing and the decision itself do not count.
fn material(content: &Content, evidence: &[Evidence]) -> String {
    let mut parts = serde_json::Map::new();
    parts.insert("scope".into(), serde_json::json!(content.scope));
    parts.insert("checks".into(), serde_json::json!(content.checks));
    parts.insert("evidence".into(), serde_json::json!(evidence));
    if !content.relationship_assertions.is_empty() {
        parts.insert(
            "relationship_assertions".into(),
            serde_json::json!(content.relationship_assertions),
        );
    }
    if !content.renewal_reviews.is_empty() {
        parts.insert("renewal_reviews".into(), serde_json::json!(content.renewal_reviews));
    }
    if !content.commercial_assessments.is_empty() {
        parts.insert(
            "commercial_assessments".into(),
            serde_json::json!(content.commercial_assessments),
        );
    }
    digest(&parts)
}

impl Cases {
    pub(crate) fn validate(&self, tx: &Tx, prior: Option<&Revision>, draft: &Draft) -> Result<()> {
        let content = &draft.content;
        content.check()?;
        owners(tx, content)?;
        shape(prior, draft)?;
        let policy = policy::pinned(&draft.evidence)?;
        if let Some(policy) = &policy {
            self.bound(tx, policy, draft)?;
        }
        for hook in &self.hooks {
            hook.guard(tx, prior, draft)?;
        }
        references(draft)?;
        if let (Some(prior), Some(next)) = (prior, &content.qualification) {
            self.progress(tx, prior, draft, next.status)?;
        }
        self.decision(tx, prior, draft, policy.as_ref())
    }

    /// The case still follows the exact policy it was tied to.
    fn bound(&self, tx: &Tx, policy: &Policy, draft: &Draft) -> Result<()> {
        let retained: bool = tx.exists(
            "SELECT 1 FROM review_policy_revision WHERE tenant_id = ? AND policy_id = ?
               AND revision = ? AND sha256 = ? AND status = 'published'",
            (tx.tenant()?, policy.policy_id.as_str(), policy.revision, policy.sha256.as_str()),
        )?;
        let scope = &draft.content.scope;
        let tied = retained
            && draft.kind == Kind::Relationship
            && *scope.policy_name == *policy.content.name
            && *scope.policy_version == *policy.binding()
            && scope.jurisdiction == policy.content.jurisdiction;
        if !tied {
            return Err(refuse(
                "WORK_POLICY_BINDING_INVALID",
                "La política del caso solo cambia al aplicar otra versión publicada.",
            ));
        }
        for rule in &policy.content.checks {
            let check = draft.content.find_check(&rule.check_id);
            if !check.is_some_and(|check| follows(rule, check, &draft.evidence)) {
                return Err(refuse(
                    "WORK_POLICY_CHECK_INVALID",
                    "Las verificaciones de la política no se pueden quitar ni debilitar.",
                )
                .with("check", rule.check_id.as_str()));
            }
        }
        Ok(())
    }

    /// Moving a deal forward needs the stage before it and, from there on, cited support.
    fn progress(
        &self,
        tx: &Tx,
        prior: &Revision,
        draft: &Draft,
        next: crate::work::Stage,
    ) -> Result<()> {
        let Some(before) = prior.content.qualification.as_ref().map(|deal| deal.status) else {
            return Ok(());
        };
        if before == next {
            return Ok(());
        }
        if !before.next().contains(&next) {
            return Err(Error::conflict(
                "QUALIFICATION_TRANSITION_INVALID",
                format!("De «{}» no se pasa directamente a «{}».", before.label(), next.label()),
            ));
        }
        if next.cited() {
            let mut shown = prior.clone();
            shown.content = draft.content.clone();
            if !self.has_cited_fit(tx, prior, &shown)? {
                return Err(refuse(
                    "QUALIFICATION_CITED_FIT_REQUIRED",
                    "Primero registra una evaluación con cita que muestre que lo que ofreces cumple lo pedido.",
                ));
            }
        }
        Ok(())
    }

    fn decision(
        &self,
        tx: &Tx,
        prior: Option<&Revision>,
        draft: &Draft,
        policy: Option<&Policy>,
    ) -> Result<()> {
        let decision = &draft.content.decision;
        let today = tx.now().date();
        if draft.expiry {
            // The system only records that an approval lapsed. It never reviews.
            let lapsed = prior.is_some_and(|prior| {
                prior.content.decision.lapsed(today)
                    && decision.disposition == Disposition::Expired
                    && decision.expires_on == prior.content.decision.expires_on
            });
            return if lapsed {
                Ok(())
            } else {
                Err(Error::forbidden(
                    "DECISION_EXPIRY_TRANSITION_INVALID",
                    "Solo una aprobación vencida se registra como vencida.",
                ))
            };
        }
        let changed = prior.is_none_or(|prior| prior.content.decision != *decision);
        let open =
            matches!(decision.disposition, Disposition::Pending | Disposition::NeedsInformation);
        if !changed || open {
            return Ok(());
        }
        tx.require("case:review")?;
        if !decision.disposition.approval() {
            return Ok(());
        }
        let content = &draft.content;
        let as_of = content.scope.as_of.max(today);
        let mut gaps = approval_gaps(content, as_of, policy.is_some());
        if draft.kind == Kind::Relationship && policy.is_none() {
            gaps.push("PUBLISHED_POLICY_REQUIRED".into());
        }
        gaps.extend(policy::gaps(policy, content, &draft.evidence, tx.now(), |rule| {
            prior.map_or(Ok(None), |prior| self.proof(tx, &prior.case_id, rule))
        })?);
        for hook in &self.hooks {
            gaps.extend(hook.gaps(tx, content, &draft.evidence)?);
        }
        if let Some(prior) = prior {
            gaps.extend(self.relationship_gaps(tx, prior)?);
        }
        if !gaps.is_empty() {
            return Err(refuse(
                "APPROVAL_REQUIRED_GAPS",
                "Falta evidencia obligatoria o está vencida. Complétala antes de aprobar.",
            )
            .with("gaps", gaps));
        }
        let person = tx.principal_id()?;
        let prepared = match prior {
            Some(prior) => {
                material(content, &draft.evidence) != material(&prior.content, &prior.evidence)
                    || preparers(tx, prior)?.contains(person)
            }
            None => false,
        };
        if *content.owner == *person || prepared {
            return Err(crate::independent());
        }
        if decision.expires_on.is_some_and(|end| end <= today) {
            return Err(refuse(
                "DECISION_EXPIRY_INVALID",
                "La aprobación debe vencer en una fecha futura.",
            )
            .on("expires_on"));
        }
        Ok(())
    }
}

fn owners(tx: &Tx, content: &Content) -> Result<()> {
    // Escalated tasks check their reviewer in their own command, so that someone who left
    // never blocks reassigning or cancelling them.
    let named = content.tasks.iter().filter(|task| task.escalation.is_none()).map(|t| &t.owner);
    let owners: BTreeSet<&str> =
        std::iter::once(&content.owner).chain(named).map(|o| &**o).collect();
    for owner in owners {
        let active = tx.exists(
            "SELECT 1 FROM identity_principal WHERE principal_id = ? AND tenant_id = ? AND active = 1",
            (owner, tx.tenant()?),
        )?;
        if !active {
            return Err(refuse(
                "WORK_OWNER_INVALID",
                "La persona responsable debe tener acceso activo a este espacio.",
            )
            .on("owner"));
        }
    }
    Ok(())
}

fn shape(prior: Option<&Revision>, draft: &Draft) -> Result<()> {
    let content = &draft.content;
    if let Alternatives::Text(text) = &content.decision.alternatives {
        let carried = prior.is_some_and(|prior| {
            matches!(&prior.content.decision.alternatives, Alternatives::Text(old) if old == text)
        });
        if !carried && !text.is_empty() {
            return Err(refuse(
                "DECISION_ALTERNATIVES_STRUCTURED_REQUIRED",
                "Escribe cada alternativa con su razón y por qué se descartó.",
            ));
        }
    }
    if (draft.kind == Kind::Opportunity) != content.qualification.is_some()
        || (draft.kind == Kind::Shortlist) != content.shortlist.is_some()
    {
        return Err(refuse(
            "WORK_KIND_MISMATCH",
            "El contenido no corresponde a este tipo de caso.",
        ));
    }
    if draft.kind != Kind::Opportunity {
        return Ok(());
    }
    let context = content.scope.commercial_context.as_ref();
    if context.is_some_and(|context| context.buyer_channel != Channel::Public) {
        return Err(refuse(
            "BUYER_CHANNEL_UNSUPPORTED",
            "La contratación pública solo sirve para vender a entidades públicas.",
        ));
    }
    if prior.is_some() {
        return Ok(());
    }
    for item in draft.evidence.iter().filter(|item| item.kind == EvidenceKind::Procurement) {
        let intent = OpportunityEvidence::read(item)?.intent;
        let same = intent.commercial_context.is_none()
            || (intent.commercial_context.as_ref() == context
                && intent.offering_kind == content.scope.offering_kind);
        if !same {
            return Err(refuse(
                "WORK_BUYER_CONTEXT_MISMATCH",
                "Empieza con lo mismo que guardaste al elegir la compra pública.",
            ));
        }
    }
    Ok(())
}

/// A check still says what its rule asks and what its source answered.
fn follows(rule: &PolicyCheck, check: &ReviewCheck, evidence: &[Evidence]) -> bool {
    let required = rule.requirement == Requirement::Required;
    if check.required != required || *check.label != *rule.label {
        return false;
    }
    if required && check.outcome == Outcome::NotApplicable {
        return false;
    }
    if rule.requirement == Requirement::NotApplicable
        && (check.outcome != Outcome::NotApplicable || check.execution != Execution::NotRequested)
    {
        return false;
    }
    if rule.collection != Collection::Reader || check.evidence_ids.is_empty() {
        return true;
    }
    let [id] = &*check.evidence_ids else { return false };
    evidence
        .iter()
        .find(|item| item.evidence_id == *id)
        .filter(|item| policy::satisfies(rule, item))
        .and_then(Evidence::list_status)
        .is_some_and(|status| (check.execution, check.outcome) == screening::reading(status))
}

fn references(draft: &Draft) -> Result<()> {
    let content = &draft.content;
    let known: HashMap<&str, &Evidence> =
        draft.evidence.iter().map(|item| (item.evidence_id.as_str(), item)).collect();
    let foreign =
        || refuse("WORK_EVIDENCE_SCOPE_INVALID", "Una referencia apunta a evidencia de otro caso.");
    let cited = content
        .tasks
        .iter()
        .flat_map(|task| task.evidence_ids.iter())
        .chain(content.checks.iter().flat_map(|check| check.evidence_ids.iter()));
    for id in cited {
        if !known.contains_key(id.as_str()) {
            return Err(foreign());
        }
    }
    for check in content.checks.iter().filter(|check| check.outcome == Outcome::NoMatch) {
        for id in &check.evidence_ids {
            let item = known.get(id.as_str()).ok_or_else(foreign)?;
            let clean = match item.kind {
                EvidenceKind::PrivateList => item.text("status") == Some("no_match_in_version"),
                EvidenceKind::Screening => item.list_status() == Some("no_name_candidate"),
                _ => {
                    return Err(refuse(
                        "CHECK_SOURCE_KIND_INVALID",
                        "Solo una lista consultada puede sostener que no hay coincidencias.",
                    ));
                }
            };
            if !clean || !item.complete {
                return Err(refuse(
                    "CHECK_SOURCE_OUTCOME_INVALID",
                    "La fuente citada no respondió que no hay coincidencias.",
                ));
            }
        }
    }
    let Some(shortlist) = &content.shortlist else { return Ok(()) };
    let selected = shortlist.candidates.iter().all(|candidate| {
        known
            .get(candidate.evidence_id.as_str())
            .is_some_and(|item| item.kind == EvidenceKind::Directory)
    });
    if !selected {
        return Err(refuse(
            "SHORTLIST_EVIDENCE_INVALID",
            "Los proveedores se eligen desde el directorio.",
        ));
    }
    if shortlist.status == ShortlistStatus::Comparable
        && !compare_quotes(shortlist, content.scope.as_of).comparable
    {
        return Err(refuse(
            "QUOTES_NOT_COMPARABLE",
            "Las cotizaciones no usan las mismas condiciones, así que no se pueden comparar.",
        ));
    }
    Ok(())
}

/// Everyone who changed what is being judged since the policy was applied. An incomplete
/// history never grants an approval.
pub(crate) fn preparers(tx: &Tx, head: &Revision) -> Result<BTreeSet<String>> {
    let rows: Vec<String> = tx.values(
        "SELECT payload_json FROM work_revision WHERE tenant_id = ? AND case_id = ?
           AND revision <= ? ORDER BY revision DESC LIMIT ?",
        (tx.tenant()?, head.case_id.as_str(), head.revision, MAX_HISTORY),
    )?;
    let broken = || {
        Error::integrity(
            "WORK_INTEGRITY_INVALID",
            "El historial guardado de este caso no es válido.",
        )
    };
    let mut people = BTreeSet::new();
    let mut newer: Option<Revision> = None;
    let scanned = rows.len() as i64;
    for payload in rows {
        let work: Revision = serde_json::from_str(&payload).map_err(|_| broken())?;
        if let Some(newer) = &newer {
            let linked = newer.revision == work.revision + 1
                && newer.previous_sha256.as_ref() == Some(&work.sha256);
            if !linked {
                return Err(broken());
            }
            if material(&newer.content, &newer.evidence) != material(&work.content, &work.evidence)
            {
                people.insert(newer.updated_by.to_string());
            }
        }
        if work.revision == 1 || work.reopened_reason.as_deref() == Some("PUBLISHED_POLICY_APPLIED")
        {
            people.insert(work.updated_by.to_string());
            return Ok(people);
        }
        newer = Some(work);
    }
    if scanned == MAX_HISTORY {
        return Err(refuse(
            "WORK_REVIEW_HISTORY_LIMIT",
            "El caso tiene demasiados cambios desde que se aplicó la política. Aplícala de nuevo.",
        ));
    }
    Err(broken())
}
