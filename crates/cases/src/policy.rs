//! Review policies: which checks a workspace demands before trusting a counterparty.

use std::collections::HashSet;

use chrono::TimeDelta;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::{Event, Key, Tx, sealed};
use traza_kit::{
    At, Check, Digest, Error, Identifier, List, Page, Result, Rule, Str, Text, choice, digest,
    rule, unchecked,
};

use crate::{
    Cases,
    work::{Content, Evidence, EvidenceKind},
};

choice! {
    pub enum Requirement {
        Required = "required" => "Obligatoria",
        Optional = "optional" => "Opcional",
        NotApplicable = "not_applicable" => "No aplica",
    }
}

choice! {
    pub enum Collection {
        Reader = "existing_reader" => "Traza la consulta",
        Manual = "manual_evidence" => "Una persona aporta la evidencia",
        PrivateList = "private_list" => "Lista propia",
    }
}

choice! {
    pub enum SubjectType {
        LegalEntity = "legal_entity" => "Empresa",
        Establishment = "establishment" => "Establecimiento",
        Project = "project" => "Proyecto",
    }
}

choice! {
    /// What moves a case to the top of the review queue.
    pub enum Priority {
        GapsFirst = "mandatory_gaps_then_candidate_findings_then_routine/1" => "Primero lo obligatorio que falta o venció, después las posibles coincidencias",
        FindingsFirst = "candidate_findings_then_mandatory_gaps_then_routine/1" => "Primero las posibles coincidencias, después lo obligatorio que falta o venció",
    }
}

choice! {
    pub enum Attention {
        Mandatory = "mandatory_evidence" => "Falta evidencia obligatoria",
        Findings = "candidate_findings" => "Posible coincidencia por revisar",
        Routine = "routine" => "Revisión de rutina",
    }
}

impl Priority {
    pub const DEFAULT: Self = Self::GapsFirst;

    /// Tier (0 is first) and reason for one case.
    pub const fn tier(self, gaps: i64, findings: i64) -> (i64, Attention) {
        let order = match self {
            Self::GapsFirst => [(gaps, Attention::Mandatory), (findings, Attention::Findings)],
            Self::FindingsFirst => [(findings, Attention::Findings), (gaps, Attention::Mandatory)],
        };
        if order[0].0 > 0 {
            (0, order[0].1)
        } else if order[1].0 > 0 {
            (1, order[1].1)
        } else {
            (2, Attention::Routine)
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PolicyCheck {
    pub check_id: Identifier,
    pub source_id: Identifier,
    pub label: Str<1, 200>,
    pub requirement: Requirement,
    pub collection: Collection,
    pub freshness_hours: i64,
    pub rationale: Text,
}

impl Check for PolicyCheck {
    fn check(&self) -> Result<(), Rule> {
        rule!(
            (1..=8760).contains(&self.freshness_hours),
            "POLICY_FRESHNESS_INVALID",
            "freshness_hours"
        );
        match self.collection {
            Collection::Reader => {
                rule!(
                    crate::screening::READERS.contains(&&*self.source_id),
                    "POLICY_SOURCE_READER_UNSUPPORTED",
                    "source_id"
                );
                rule!(
                    *self.check_id == format!("source-{}", self.source_id),
                    "POLICY_SOURCE_CHECK_ID_MISMATCH",
                    "check_id"
                );
            }
            Collection::PrivateList => {
                rule!(
                    self.source_id.starts_with("plist_")
                        && *self.check_id == format!("private-list-{}", self.source_id),
                    "POLICY_PRIVATE_LIST_CHECK_ID_MISMATCH",
                    "check_id"
                );
            }
            Collection::Manual => rule!(
                !self.check_id.starts_with("source-"),
                "POLICY_MANUAL_CHECK_ID_RESERVED",
                "check_id"
            ),
        }
        Ok(())
    }
}

fn yes() -> bool {
    true
}
fn reviewer() -> String {
    "reviewer".into()
}
fn default_priority() -> Priority {
    Priority::DEFAULT
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PolicyContent {
    pub name: Str<3, 200>,
    pub purpose: Text,
    pub subject_type: SubjectType,
    pub jurisdiction: Str<2, 100>,
    pub checks: List<PolicyCheck, 20>,
    #[serde(default = "yes")]
    pub independent_reviewer: bool,
    #[serde(default = "reviewer")]
    pub review_role: String,
    #[serde(default = "default_priority")]
    pub priority_rule: Priority,
    pub change_reason: Text,
}

impl Check for PolicyContent {
    fn check(&self) -> Result<(), Rule> {
        self.checks.check()?;
        rule!(!self.checks.is_empty(), "POLICY_CHECK_REQUIRED", "checks");
        rule!(self.independent_reviewer, "POLICY_INDEPENDENCE_REQUIRED", "independent_reviewer");
        rule!(self.review_role == "reviewer", "POLICY_ROLE_INVALID", "review_role");
        let ids: HashSet<_> = self.checks.iter().map(|check| &check.check_id).collect();
        rule!(ids.len() == self.checks.len(), "POLICY_DUPLICATE_CHECK", "checks");
        for collection in [Collection::Reader, Collection::PrivateList] {
            let mut seen = HashSet::new();
            for check in self.checks.iter().filter(|check| check.collection == collection) {
                rule!(seen.insert(&check.source_id), "POLICY_DUPLICATE_SOURCE", "checks");
            }
        }
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DraftPolicy {
    pub expected_revision: i64,
    pub content: PolicyContent,
}

impl Check for DraftPolicy {
    fn check(&self) -> Result<(), Rule> {
        self.content.check()
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PublishPolicy {
    pub expected_revision: i64,
    pub content_sha256: Digest,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ApplyPolicy {
    pub expected_revision: i64,
    pub policy_id: Identifier,
    pub policy_revision: i64,
    pub policy_sha256: Digest,
}
unchecked!(PublishPolicy, ApplyPolicy);

choice! {
    pub enum PolicyStatus {
        Draft = "draft" => "Borrador",
        Published = "published" => "Publicada",
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Policy {
    pub schema_version: String,
    pub policy_id: Identifier,
    pub tenant_id: Identifier,
    pub revision: i64,
    pub status: PolicyStatus,
    pub content: PolicyContent,
    pub updated_by: Identifier,
    pub updated_at: At,
    pub previous_sha256: Option<Digest>,
    pub sha256: Digest,
}

impl Policy {
    /// Text that ties a case to this exact version.
    pub fn binding(&self) -> String {
        format!("{}@{}:{}", self.policy_id, self.revision, self.sha256)
    }

    pub fn rule(&self, check: &str) -> Option<&PolicyCheck> {
        self.content.checks.iter().find(|rule| *rule.check_id == *check)
    }
}

/// What a policy will ask for, before publishing it.
#[derive(Debug, Clone, Serialize)]
pub struct PolicyPreview {
    pub content: PolicyContent,
    pub content_sha256: String,
    pub required_checks: Vec<Identifier>,
    pub manual_requirements: Vec<Identifier>,
    pub readers: Vec<Identifier>,
    pub private_lists: Vec<Identifier>,
    pub not_applicable: Vec<Identifier>,
    pub priority_explanation: String,
    pub limitations: Vec<&'static str>,
}

pub fn preview(content: PolicyContent) -> PolicyPreview {
    let pick = |keep: &dyn Fn(&PolicyCheck) -> bool, source: bool| -> Vec<Identifier> {
        content
            .checks
            .iter()
            .filter(|check| keep(check))
            .map(|check| if source { check.source_id.clone() } else { check.check_id.clone() })
            .collect()
    };
    let applies = |check: &PolicyCheck| check.requirement != Requirement::NotApplicable;
    let private = pick(&|c| c.collection == Collection::PrivateList && applies(c), true);
    let mut limitations = vec![
        "La prueba revisa la configuración. No consulta fuentes ni aprueba a nadie.",
        "Publicar no acredita vigencia legal, licencia ni disponibilidad de un proveedor.",
        "Una fuente no disponible sigue pendiente. No cuenta como ausencia de hallazgos.",
        "Toda aprobación requiere otra persona con permiso vigente.",
    ];
    if !private.is_empty() {
        limitations.push(
            "Una lista propia es un registro tuyo. No aparecer en ella no equivale a aprobación, y una versión nueva obliga a verificar otra vez.",
        );
    }
    PolicyPreview {
        content_sha256: digest(&content),
        required_checks: pick(&|c| c.requirement == Requirement::Required, false),
        manual_requirements: pick(
            &|c| c.collection == Collection::Manual && c.requirement == Requirement::Required,
            false,
        ),
        readers: pick(&|c| c.collection == Collection::Reader && applies(c), true),
        private_lists: private,
        not_applicable: pick(&|c| !applies(c), false),
        priority_explanation: format!(
            "{}. Es un orden de trabajo, no una medida de riesgo.",
            content.priority_rule.label()
        ),
        limitations,
        content,
    }
}

/// The published policy a case is tied to.
pub fn pinned(evidence: &[Evidence]) -> Result<Option<Policy>> {
    let mut policies = evidence.iter().filter(|item| item.kind == EvidenceKind::Policy);
    let Some(item) = policies.next() else { return Ok(None) };
    let policy: Option<Policy> = serde_json::from_value(item.payload.clone().into()).ok();
    policy
        .filter(|policy| policies.next().is_none() && policy.status == PolicyStatus::Published)
        .map(Some)
        .ok_or_else(|| {
            Error::integrity("WORK_POLICY_INVALID", "La política guardada en el caso no es válida.")
        })
}

/// Only the source a rule names can satisfy it. A person's check rests on a kept file instead,
/// see [`Hook::proof`](crate::Hook::proof).
pub(crate) fn satisfies(rule: &PolicyCheck, item: &Evidence) -> bool {
    let named = |outer: &str, inner: &str| {
        item.payload.get(outer).and_then(|v| v.get(inner)).and_then(|v| v.as_str())
            == Some(&*rule.source_id)
    };
    match rule.collection {
        Collection::Reader => item.kind == EvidenceKind::Screening && named("check", "source_id"),
        Collection::PrivateList => {
            item.kind == EvidenceKind::PrivateList && named("list", "list_id")
        }
        Collection::Manual => false,
    }
}

/// Mandatory checks without current evidence. Age counts from when the source was read.
/// `proof` tells when the file behind a person's check was accepted.
pub fn gaps(
    policy: Option<&Policy>,
    content: &Content,
    evidence: &[Evidence],
    now: At,
    proof: impl Fn(&PolicyCheck) -> Result<Option<At>>,
) -> Result<Vec<String>> {
    let Some(policy) = policy else { return Ok(Vec::new()) };
    let mut gaps = Vec::new();
    for rule in policy.content.checks.iter().filter(|r| r.requirement == Requirement::Required) {
        let lasts = |from: At| from <= now && from + TimeDelta::hours(rule.freshness_hours) > now;
        if rule.collection == Collection::Manual {
            if !proof(rule)?.is_some_and(lasts) {
                gaps.push(format!("POLICY_EVIDENCE_REQUIRED:{}", rule.check_id));
            }
            continue;
        }
        let found: Vec<_> = content
            .find_check(&rule.check_id)
            .into_iter()
            .flat_map(|check| check.evidence_ids.iter())
            .filter_map(|id| evidence.iter().find(|item| item.evidence_id == *id))
            .filter(|item| satisfies(rule, item))
            .collect();
        let fresh = |item: &&Evidence| item.complete && lasts(item.observed_at);
        if found.is_empty() || !found.iter().all(fresh) {
            gaps.push(format!("POLICY_EVIDENCE_REQUIRED:{}", rule.check_id));
        }
    }
    Ok(gaps)
}

fn read(row: &traza_db::Row<'_>) -> traza_db::rusqlite::Result<(String, String)> {
    Ok((row.get(0)?, row.get(1)?))
}

impl Cases {
    /// One version of a policy, or its newest one.
    pub fn policy(
        &self,
        tx: &Tx,
        id: &str,
        revision: Option<i64>,
        published: bool,
    ) -> Result<Policy> {
        tx.require(if published { "case:read" } else { "policy:manage" })?;
        let row = tx.one(
            "SELECT sha256, payload_json FROM review_policy_revision
             WHERE tenant_id = ?1 AND policy_id = ?2 AND (?3 IS NULL OR revision = ?3)
               AND (?4 = 0 OR status = 'published') ORDER BY revision DESC LIMIT 1",
            (tx.tenant()?, id, revision, published),
            read,
        )?;
        let (sha, payload) = row.ok_or_else(|| {
            Error::missing("POLICY_NOT_FOUND", "Esa política no existe o no está publicada.")
        })?;
        traza_kit::canon::verify_sealed(&payload, "sha256", &sha)?;
        Ok(serde_json::from_str(&payload)?)
    }

    /// The exact published version a request names.
    pub(crate) fn published(&self, tx: &Tx, id: &str, revision: i64, sha: &str) -> Result<Policy> {
        let policy = self.policy(tx, id, Some(revision), true)?;
        if *policy.sha256 == *sha {
            return Ok(policy);
        }
        Err(Error::conflict("POLICY_SELECTION_MISMATCH", "La política cambió. Elígela de nuevo."))
    }

    pub fn policies(
        &self,
        tx: &Tx,
        published: bool,
        after: &str,
        limit: usize,
    ) -> Result<Page<Policy>> {
        tx.require(if published { "case:read" } else { "policy:manage" })?;
        let ids: Vec<(String, i64)> = tx.all(
            "SELECT policy_id, max(revision) FROM review_policy_revision
             WHERE tenant_id = ? AND policy_id > ? AND (? = 0 OR status = 'published')
             GROUP BY policy_id ORDER BY policy_id LIMIT ?",
            (tx.tenant()?, after, published, limit as i64 + 1),
            |row| Ok((row.get(0)?, row.get(1)?)),
        )?;
        let next_cursor = (ids.len() > limit).then(|| ids[limit - 1].0.clone());
        let items = ids
            .iter()
            .take(limit)
            .map(|(id, revision)| self.policy(tx, id, Some(*revision), published))
            .collect::<Result<_>>()?;
        Ok(Page { items, next_cursor })
    }

    pub fn policy_history(
        &self,
        tx: &Tx,
        id: &str,
        published: bool,
        before: Option<i64>,
        limit: usize,
    ) -> Result<Page<Policy>> {
        self.policy(tx, id, None, published)?;
        let revisions: Vec<i64> = tx.values(
            "SELECT revision FROM review_policy_revision
             WHERE tenant_id = ?1 AND policy_id = ?2 AND (?3 IS NULL OR revision < ?3)
               AND (?4 = 0 OR status = 'published') ORDER BY revision DESC LIMIT ?5",
            (tx.tenant()?, id, before, published, limit as i64 + 1),
        )?;
        let next_cursor = (revisions.len() > limit).then(|| revisions[limit - 1].to_string());
        let items = revisions
            .iter()
            .take(limit)
            .map(|revision| self.policy(tx, id, Some(*revision), published))
            .collect::<Result<_>>()?;
        Ok(Page { items, next_cursor })
    }

    /// The result of a command that already ran with this key.
    pub fn policy_operation(&self, tx: &Tx, key: &str, request: &str) -> Result<Option<Policy>> {
        tx.require("policy:manage")?;
        let row = tx.one(
            "SELECT principal_id, request_sha256, policy_id, revision FROM review_policy_operation
             WHERE tenant_id = ? AND key_hash = ?",
            (tx.tenant()?, digest(&key)),
            |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, String>(2)?,
                    row.get::<_, i64>(3)?,
                ))
            },
        )?;
        let Some((person, stored, id, revision)) = row else { return Ok(None) };
        if person != tx.principal_id()? || stored != request {
            return Err(Error::conflict(
                "POLICY_OPERATION_MISMATCH",
                "Esa clave ya se usó para otro cambio de política.",
            ));
        }
        self.policy(tx, &id, Some(revision), false).map(Some)
    }

    fn keep_policy(
        &self,
        tx: &Tx,
        content: &PolicyContent,
        status: PolicyStatus,
        prior: Option<&Policy>,
        key: &Key,
        request: &str,
    ) -> Result<Policy> {
        for hook in &self.hooks {
            hook.policy(tx, content)?;
        }
        let person = tx.principal_id()?;
        let id = prior.map_or_else(|| tx.id("policy"), |prior| prior.policy_id.to_string());
        let (payload, sha) = sealed(
            &json!({
                "schema_version": "review-policy/1",
                "tenant_id": tx.tenant()?,
                "policy_id": id,
                "revision": prior.map_or(1, |prior| prior.revision + 1),
                "status": status,
                "content": content,
                "updated_by": person,
                "updated_at": tx.now(),
                "previous_sha256": prior.map(|prior| &prior.sha256),
            }),
            "sha256",
        )?;
        if payload.len() > 65_536 {
            return Err(Error::invalid("POLICY_TOO_LARGE", "La política es demasiado larga."));
        }
        let policy: Policy = serde_json::from_str(&payload)?;
        tx.run(
            "INSERT INTO review_policy_revision VALUES (?, ?, ?, ?, ?, ?, ?)",
            (tx.tenant()?, &id, policy.revision, status, person, &sha, payload),
        )?;
        tx.run(
            "INSERT INTO review_policy_operation VALUES (?, ?, ?, ?, ?, ?)",
            (tx.tenant()?, digest(&key.as_str()), person, request, &id, policy.revision),
        )?;
        tx.audit(
            Event::new(&format!("review_policy.{status}"), "policy:manage", "review_policy", &id)
                .reason("versioned_review_policy")
                .meta("revision", policy.revision)
                .meta("sha256", &policy.sha256)
                .meta("previous_sha256", &policy.previous_sha256),
        )?;
        Ok(policy)
    }

    pub fn create_policy(&self, tx: &Tx, content: &PolicyContent, key: &Key) -> Result<Policy> {
        let request = crate::request_hash("create", content);
        if let Some(done) = self.policy_operation(tx, key.as_str(), &request)? {
            return Ok(done);
        }
        self.keep_policy(tx, content, PolicyStatus::Draft, None, key, &request)
    }

    pub fn draft_policy(&self, tx: &Tx, id: &str, body: &DraftPolicy, key: &Key) -> Result<Policy> {
        let request = crate::request_hash(&format!("draft:{id}"), body);
        if let Some(done) = self.policy_operation(tx, key.as_str(), &request)? {
            return Ok(done);
        }
        let prior = self.policy_head(tx, id, body.expected_revision)?;
        self.keep_policy(tx, &body.content, PolicyStatus::Draft, Some(&prior), key, &request)
    }

    pub fn publish_policy(
        &self,
        tx: &Tx,
        id: &str,
        body: &PublishPolicy,
        key: &Key,
    ) -> Result<Policy> {
        let request = crate::request_hash(&format!("publish:{id}"), body);
        if let Some(done) = self.policy_operation(tx, key.as_str(), &request)? {
            return Ok(done);
        }
        let prior = self.policy_head(tx, id, body.expected_revision)?;
        if prior.status != PolicyStatus::Draft {
            return Err(Error::conflict(
                "POLICY_DRAFT_REQUIRED",
                "Esa versión ya está publicada. Guarda un borrador nuevo para cambiarla.",
            ));
        }
        if digest(&prior.content) != *body.content_sha256 {
            return Err(Error::conflict(
                "POLICY_PREVIEW_MISMATCH",
                "El borrador cambió desde que lo probaste.",
            ));
        }
        self.keep_policy(tx, &prior.content, PolicyStatus::Published, Some(&prior), key, &request)
    }

    fn policy_head(&self, tx: &Tx, id: &str, expected: i64) -> Result<Policy> {
        let prior = self.policy(tx, id, None, false)?;
        if prior.revision == expected {
            return Ok(prior);
        }
        Err(Error::conflict("POLICY_VERSION_CONFLICT", "La política cambió. Ábrela de nuevo."))
    }
}
