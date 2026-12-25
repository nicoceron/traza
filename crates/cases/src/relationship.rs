//! Links between a company and another company, site, project or brand, asserted by a person
//! inside one case. They never become public facts.

use std::collections::{BTreeSet, HashSet};

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::{Key, Tx};
use traza_kit::{
    At, Check, Digest, Error, Identifier, List, Result, Rule, Str, choice, digest, rule,
};

use crate::{
    Cases, Draft,
    citation::{Bound, Citation, ExtractionReview, Resolved, Standing},
    work::{Content, Evidence, EvidenceKind, Kind, Revision},
};

choice! {
    pub enum EntityKind {
        Company = "company" => "Empresa",
        Site = "site" => "Sede",
        Project = "project" => "Proyecto",
        Brand = "brand" => "Marca",
    }
}

choice! {
    pub enum Relation {
        Supplies = "supplies_to" => "Le vende a",
        Operates = "operates_at" => "Opera en",
        Participates = "participates_in" => "Participa en",
        Uses = "uses_brand" => "Usa la marca",
    }
}

impl Relation {
    pub const fn target(self) -> EntityKind {
        match self {
            Self::Supplies => EntityKind::Company,
            Self::Operates => EntityKind::Site,
            Self::Participates => EntityKind::Project,
            Self::Uses => EntityKind::Brand,
        }
    }
}

choice! {
    pub enum RelationReview {
        Proposed = "proposed" => "Por revisar",
        Accepted = "accepted" => "Aceptada",
        Rejected = "rejected" => "Rechazada",
        Disputed = "disputed" => "En disputa",
        Withdrawn = "withdrawn" => "Retirada",
    }
}

choice! {
    pub enum EvidenceState {
        Current = "current" => "Vigente",
        AssertionChanged = "assertion_changed" => "Cambió la afirmación",
        ScopeChanged = "scope_changed" => "Cambió el alcance del caso",
        EvidenceChanged = "evidence_changed" => "Cambió la evidencia",
        EvidenceUnavailable = "evidence_unavailable" => "La evidencia no está disponible",
        Withdrawn = "withdrawn" => "Retirada",
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum Endpoint {
    Directory { evidence_id: Identifier, evidence_sha256: Digest },
    Document { entity_kind: EntityKind, citation: Citation },
}

impl Endpoint {
    fn entity(&self) -> EntityKind {
        match self {
            Self::Directory { .. } => EntityKind::Company,
            Self::Document { entity_kind, .. } => *entity_kind,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Terms {
    pub source: Endpoint,
    pub target: Endpoint,
    pub relation: Relation,
    pub as_of: NaiveDate,
    #[serde(default)]
    pub valid_from: Option<NaiveDate>,
    #[serde(default)]
    pub valid_to: Option<NaiveDate>,
    #[serde(default = "declared")]
    pub date_basis: String,
}

fn declared() -> String {
    "reviewer_declared".into()
}

impl Check for Terms {
    fn check(&self) -> Result<(), Rule> {
        for endpoint in [&self.source, &self.target] {
            if let Endpoint::Document { citation, .. } = endpoint {
                rule!(citation.document().is_some(), "RELATIONSHIP_ENDPOINT_BINDING_INVALID");
            }
        }
        rule!(
            self.source.entity() == EntityKind::Company
                && self.target.entity() == self.relation.target(),
            "RELATIONSHIP_ENDPOINT_TYPES_INVALID"
        );
        let same = match (&self.source, &self.target) {
            (Endpoint::Document { citation: a, .. }, Endpoint::Document { citation: b, .. }) => {
                a == b
            }
            (a, b) => a == b,
        };
        rule!(!same, "RELATIONSHIP_SELF_REFERENCE");
        if let (Some(from), Some(to)) = (self.valid_from, self.valid_to) {
            rule!(from <= to, "RELATIONSHIP_DATES_INVALID", "valid_to");
        }
        rule!(self.date_basis == "reviewer_declared", "RELATIONSHIP_DATES_INVALID", "date_basis");
        Ok(())
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BoundEndpoint {
    pub selection: Endpoint,
    pub label_sha256: Digest,
    #[serde(default)]
    pub citation: Option<Bound>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RecordRelationship {
    pub expected_revision: i64,
    pub expected_sha256: Digest,
    pub assertion_id: Identifier,
    #[serde(default)]
    pub prior_sha256: Option<Digest>,
    pub terms: Terms,
    pub citations: List<Citation, 4>,
    pub rationale: Str<10, 2000>,
}

impl Check for RecordRelationship {
    fn check(&self) -> Result<(), Rule> {
        self.terms.check()?;
        let unique: HashSet<_> = self.citations.iter().collect();
        rule!(!unique.is_empty(), "RELATIONSHIP_DOCUMENT_SUPPORT_REQUIRED", "citations");
        rule!(unique.len() == self.citations.len(), "RELATIONSHIP_CITATION_DUPLICATE", "citations");
        rule!(
            self.citations.iter().all(|citation| citation.document().is_some()),
            "RELATIONSHIP_DOCUMENT_SUPPORT_REQUIRED",
            "citations"
        );
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReviewRelationship {
    pub expected_revision: i64,
    pub expected_sha256: Digest,
    pub assertion_sha256: Digest,
    pub review: RelationReview,
    pub rationale: Str<10, 2000>,
}

impl Check for ReviewRelationship {
    fn check(&self) -> Result<(), Rule> {
        let decided = matches!(
            self.review,
            RelationReview::Accepted | RelationReview::Rejected | RelationReview::Disputed
        );
        rule!(decided, "RELATIONSHIP_REVIEW_INVALID", "review");
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WithdrawRelationship {
    pub expected_revision: i64,
    pub expected_sha256: Digest,
    pub assertion_sha256: Digest,
    pub rationale: Str<10, 2000>,
}
traza_kit::unchecked!(WithdrawRelationship);

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Relationship {
    pub schema_version: String,
    pub assertion_id: Identifier,
    pub version: i64,
    pub terms: Terms,
    pub source: BoundEndpoint,
    pub target: BoundEndpoint,
    pub citations: List<Bound, 4>,
    pub scope_sha256: Digest,
    pub rationale: Str<10, 2000>,
    pub material_authors: List<Identifier, 100>,
    pub review: RelationReview,
    pub review_reason: Str<0, 2000>,
    pub reviewed_by: Option<Identifier>,
    pub reviewed_at: Option<At>,
    pub updated_by: Identifier,
    pub updated_at: At,
    pub previous_sha256: Option<Digest>,
    pub sha256: Digest,
}

impl Relationship {
    fn standing(&self) -> bool {
        !matches!(self.review, RelationReview::Rejected | RelationReview::Withdrawn)
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct RelationshipInterpretation {
    pub assertion_id: Identifier,
    pub assertion_sha256: Digest,
    pub evidence_state: EvidenceState,
    pub date_coverage: &'static str,
    pub source_label: Option<String>,
    pub target_label: Option<String>,
    pub quotes: Vec<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct RelationshipView {
    pub tenant_id: Identifier,
    pub case_id: Identifier,
    pub revision: i64,
    pub work_sha256: Digest,
    pub checked_at: At,
    pub items: Vec<RelationshipInterpretation>,
}

/// Everything a relationship rests on, resolved against the current evidence.
struct Support {
    source: (BoundEndpoint, String),
    target: (BoundEndpoint, String),
    citations: Vec<Resolved>,
}

impl Support {
    fn matches(&self, item: &Relationship) -> bool {
        self.source.0 == item.source
            && self.target.0 == item.target
            && self.citations.len() == item.citations.len()
            && self
                .citations
                .iter()
                .zip(&item.citations)
                .all(|(found, bound)| found.bound == *bound)
    }
}

pub(crate) fn scope_hash(content: &Content) -> String {
    digest(&content.scope)
}

/// The scope or a company used by a relationship changed.
pub(crate) fn basis_changed(
    prior: Option<&Revision>,
    content: &Content,
    evidence: &[Evidence],
) -> bool {
    let Some(prior) = prior.filter(|_| !content.relationship_assertions.is_empty()) else {
        return false;
    };
    if content.scope != prior.content.scope {
        return true;
    }
    content
        .relationship_assertions
        .iter()
        .filter(|item| item.standing())
        .flat_map(|item| [&item.source.selection, &item.target.selection])
        .filter_map(|endpoint| match endpoint {
            Endpoint::Directory { evidence_id, .. } => Some(evidence_id),
            Endpoint::Document { .. } => None,
        })
        .any(|id| {
            let now = evidence.iter().find(|item| item.evidence_id == *id);
            now != prior.evidence(id)
        })
}

fn stale(code: &'static str) -> Error {
    Error::conflict(code, "La relación cambió. Ábrela de nuevo.")
}

fn outdated() -> Error {
    Error::conflict(
        "RELATIONSHIP_EVIDENCE_CHANGED",
        "Lo que cita esta relación cambió. Regístrala de nuevo con los datos de hoy.",
    )
}

impl Cases {
    fn endpoint(
        &self,
        tx: &Tx,
        work: &Revision,
        selected: &Endpoint,
        blocked: &BTreeSet<String>,
    ) -> Result<(BoundEndpoint, String)> {
        let bind = |label: &str, citation| -> Result<BoundEndpoint> {
            Ok(BoundEndpoint {
                selection: selected.clone(),
                label_sha256: crate::digest_of(&label)?,
                citation,
            })
        };
        match selected {
            Endpoint::Document { citation, .. } => {
                let found = self.resolve(tx, work, citation, blocked)?;
                if found.value.trim().is_empty() || !found.quote.contains(&found.value) {
                    return Err(Error::invalid(
                        "RELATIONSHIP_ENDPOINT_TEXT_REQUIRED",
                        "Elige un nombre que aparezca tal cual en el texto citado.",
                    ));
                }
                Ok((bind(&found.value, Some(found.bound))?, found.value))
            }
            Endpoint::Directory { evidence_id, evidence_sha256 } => {
                let evidence = work
                    .evidence(evidence_id)
                    .filter(|item| item.sha256 == *evidence_sha256)
                    .ok_or_else(outdated)?;
                if blocked.contains(evidence_id.as_str()) {
                    return Err(Error::conflict(
                        "RELATIONSHIP_EVIDENCE_UNAVAILABLE",
                        "La fuente de esa empresa no está disponible ahora.",
                    ));
                }
                let name = evidence
                    .text("name")
                    .filter(|_| evidence.kind == EvidenceKind::Directory && evidence.complete)
                    .ok_or_else(|| {
                        Error::invalid(
                            "RELATIONSHIP_ENDPOINT_INVALID",
                            "Usa una empresa elegida desde el directorio.",
                        )
                    })?;
                Ok((bind(name, None)?, name.to_owned()))
            }
        }
    }

    /// The name of one side, also when the relationship no longer stands.
    pub(crate) fn named_side(&self, tx: &Tx, work: &Revision, side: &Endpoint) -> Result<String> {
        let name = match side {
            Endpoint::Directory { evidence_id, .. } => {
                work.evidence(evidence_id).and_then(|item| item.text("name")).map(str::to_owned)
            }
            Endpoint::Document { citation, .. } => {
                match self.resolve(tx, work, citation, &BTreeSet::new()) {
                    Ok(found) => Some(found.value),
                    Err(error) => Standing::of(error).map(|_| None)?,
                }
            }
        };
        Ok(name.unwrap_or_else(|| "un dato que ya no está disponible".into()))
    }

    fn support<'a>(
        &self,
        tx: &Tx,
        work: &Revision,
        terms: &Terms,
        citations: impl Iterator<Item = &'a Citation>,
    ) -> Result<Support> {
        let blocked = self.blocked(tx, work)?;
        Ok(Support {
            source: self.endpoint(tx, work, &terms.source, &blocked)?,
            target: self.endpoint(tx, work, &terms.target, &blocked)?,
            citations: citations
                .map(|citation| self.resolve(tx, work, citation, &blocked))
                .collect::<Result<_>>()?,
        })
    }

    fn relationship_head(&self, tx: &Tx, case: &str, revision: i64, sha: &str) -> Result<Revision> {
        let work = self.get(tx, case, None)?;
        if !matches!(work.kind, Kind::Relationship | Kind::Shortlist) {
            return Err(Error::invalid(
                "RELATIONSHIP_WORK_KIND_INVALID",
                "Las relaciones se registran en casos de contraparte o de proveedores.",
            ));
        }
        if work.revision != revision || *work.sha256 != *sha {
            return Err(Error::conflict(
                "RELATIONSHIP_WORK_CHANGED",
                "El caso cambió. Ábrelo de nuevo.",
            ));
        }
        Ok(work)
    }

    fn keep_relationship(
        &self,
        tx: &Tx,
        work: Revision,
        item: Relationship,
        key: &Key,
        request: String,
    ) -> Result<Revision> {
        let mut draft = Draft::from(&work);
        let list = &mut draft.content.relationship_assertions;
        list.retain(|old| old.assertion_id != item.assertion_id);
        list.try_push(item).map_err(|_| {
            Error::invalid("RELATIONSHIP_LIMIT", "Un caso guarda hasta veinte relaciones.")
        })?;
        draft.content.decision = Default::default();
        draft.reopened = Some("RELATIONSHIP_ASSERTION_CHANGED".into());
        draft.relationships = true;
        self.append(tx, &work, draft, key, &request)
    }

    pub fn record_relationship(
        &self,
        tx: &Tx,
        case: &str,
        body: &RecordRelationship,
        key: &Key,
    ) -> Result<Revision> {
        tx.require("case:write")?;
        let request = crate::request_hash(&format!("relationship-record:{case}"), body);
        if let Some(done) = self.operation(tx, key, &request)? {
            return Ok(done);
        }
        let work =
            self.relationship_head(tx, case, body.expected_revision, &body.expected_sha256)?;
        let old = work
            .content
            .relationship_assertions
            .iter()
            .find(|i| i.assertion_id == body.assertion_id);
        if old.map(|item| &item.sha256) != body.prior_sha256.as_ref() {
            return Err(stale("RELATIONSHIP_ASSERTION_CHANGED"));
        }
        let support = self.support(tx, &work, &body.terms, body.citations.iter())?;
        let mut authors: BTreeSet<String> = old
            .iter()
            .flat_map(|item| item.material_authors.iter().map(ToString::to_string))
            .collect();
        authors.insert(tx.principal_id()?.to_owned());
        let bound: Vec<&Bound> = support.citations.iter().map(|found| &found.bound).collect();
        let item: Relationship = crate::seal(&json!({
            "schema_version": "private-relationship/1",
            "assertion_id": body.assertion_id,
            "version": old.map_or(1, |item| item.version + 1),
            "terms": body.terms,
            "source": support.source.0,
            "target": support.target.0,
            "citations": bound,
            "scope_sha256": scope_hash(&work.content),
            "rationale": body.rationale,
            "material_authors": authors,
            "review": RelationReview::Proposed,
            "review_reason": "",
            "reviewed_by": null,
            "reviewed_at": null,
            "updated_by": tx.principal_id()?,
            "updated_at": tx.now(),
            "previous_sha256": old.map(|item| &item.sha256),
        }))?;
        self.keep_relationship(tx, work, item, key, request)
    }

    #[allow(clippy::too_many_arguments)]
    fn settle_relationship(
        &self,
        tx: &Tx,
        work: Revision,
        assertion: &str,
        expected: &Digest,
        review: RelationReview,
        reason: &str,
        key: &Key,
        request: String,
    ) -> Result<Revision> {
        let old = work
            .content
            .relationship_assertions
            .iter()
            .find(|item| *item.assertion_id == *assertion && item.sha256 == *expected)
            .ok_or_else(|| stale("RELATIONSHIP_ASSERTION_CHANGED"))?;
        if old.review == RelationReview::Withdrawn || old.review == review {
            return Err(Error::invalid(
                "RELATIONSHIP_REVIEW_UNCHANGED",
                "Elige un resultado distinto o registra la relación de nuevo.",
            ));
        }
        let person = tx.principal_id()?;
        if review == RelationReview::Accepted {
            if old.material_authors.iter().any(|author| *author == *person) {
                return Err(crate::independent());
            }
            if *old.scope_sha256 != *scope_hash(&work.content) {
                return Err(outdated());
            }
            let support =
                self.support(tx, &work, &old.terms, old.citations.iter().map(|b| &b.selection))?;
            if !support.matches(old) {
                return Err(outdated());
            }
            let read = support.citations.iter().map(|found| &found.bound).chain(
                [&support.source.0, &support.target.0].into_iter().flat_map(|e| &e.citation),
            );
            if read.into_iter().any(|b| b.extraction_review != Some(ExtractionReview::Accepted)) {
                return Err(Error::invalid(
                    "RELATIONSHIP_EXTRACTION_REVIEW_REQUIRED",
                    "Cita datos que nadie más ha revisado. Revísalos en Documentos y registra la relación de nuevo.",
                ));
            }
        }
        let mut raw = serde_json::to_value(old)?;
        for (name, value) in [
            ("version", json!(old.version + 1)),
            ("previous_sha256", json!(old.sha256)),
            ("review", json!(review)),
            ("review_reason", json!(reason)),
            ("reviewed_by", json!(person)),
            ("reviewed_at", json!(tx.now())),
            ("updated_by", json!(person)),
            ("updated_at", json!(tx.now())),
        ] {
            raw[name] = value;
        }
        let item: Relationship = crate::seal(&raw)?;
        self.keep_relationship(tx, work, item, key, request)
    }

    pub fn review_relationship(
        &self,
        tx: &Tx,
        case: &str,
        assertion: &str,
        body: &ReviewRelationship,
        key: &Key,
    ) -> Result<Revision> {
        tx.require("case:write")?;
        let request = crate::request_hash(&format!("relationship-review:{case}:{assertion}"), body);
        if let Some(done) = self.operation(tx, key, &request)? {
            return Ok(done);
        }
        tx.require("case:review")?;
        let work =
            self.relationship_head(tx, case, body.expected_revision, &body.expected_sha256)?;
        self.settle_relationship(
            tx,
            work,
            assertion,
            &body.assertion_sha256,
            body.review,
            &body.rationale,
            key,
            request,
        )
    }

    pub fn withdraw_relationship(
        &self,
        tx: &Tx,
        case: &str,
        assertion: &str,
        body: &WithdrawRelationship,
        key: &Key,
    ) -> Result<Revision> {
        tx.require("case:write")?;
        let request =
            crate::request_hash(&format!("relationship-withdraw:{case}:{assertion}"), body);
        if let Some(done) = self.operation(tx, key, &request)? {
            return Ok(done);
        }
        let work =
            self.relationship_head(tx, case, body.expected_revision, &body.expected_sha256)?;
        self.settle_relationship(
            tx,
            work,
            assertion,
            &body.assertion_sha256,
            RelationReview::Withdrawn,
            &body.rationale,
            key,
            request,
        )
    }

    /// Checks every relationship of `work` against the current case and evidence.
    pub fn relationships(&self, tx: &Tx, work: &Revision) -> Result<RelationshipView> {
        let head = self.get(tx, &work.case_id, None)?;
        let today = tx.now().date();
        let mut items = Vec::new();
        for item in &work.content.relationship_assertions {
            let now = head
                .content
                .relationship_assertions
                .iter()
                .find(|now| now.assertion_id == item.assertion_id);
            let mut found = None;
            let state = if now.is_none_or(|now| now.sha256 != item.sha256) {
                EvidenceState::AssertionChanged
            } else if item.review == RelationReview::Withdrawn {
                EvidenceState::Withdrawn
            } else if *item.scope_sha256 != *scope_hash(&head.content) {
                EvidenceState::ScopeChanged
            } else {
                let selected = item.citations.iter().map(|bound| &bound.selection);
                match self.support(tx, &head, &item.terms, selected) {
                    Ok(support) if support.matches(item) => {
                        found = Some(support);
                        EvidenceState::Current
                    }
                    Ok(_) => EvidenceState::EvidenceChanged,
                    Err(error) => match Standing::of(error)? {
                        Standing::Changed => EvidenceState::EvidenceChanged,
                        Standing::Unavailable => EvidenceState::EvidenceUnavailable,
                    },
                }
            };
            let (from, to) = (item.terms.valid_from, item.terms.valid_to);
            let coverage =
                if from.is_some_and(|from| today < from) || to.is_some_and(|to| today > to) {
                    "outside_declared_interval"
                } else if from.is_some() && to.is_some() {
                    "within_declared_interval"
                } else {
                    "unknown"
                };
            let (labels, quotes) = found.map_or((None, Vec::new()), |support| {
                let quotes = support.citations.into_iter().map(|found| found.quote).collect();
                (Some((support.source.1, support.target.1)), quotes)
            });
            let (source_label, target_label) = labels.unzip();
            items.push(RelationshipInterpretation {
                assertion_id: item.assertion_id.clone(),
                assertion_sha256: item.sha256.clone(),
                evidence_state: state,
                date_coverage: coverage,
                source_label,
                target_label,
                quotes,
            });
        }
        Ok(RelationshipView {
            tenant_id: work.tenant_id.clone(),
            case_id: work.case_id.clone(),
            revision: work.revision,
            work_sha256: work.sha256.clone(),
            checked_at: tx.now(),
            items,
        })
    }

    /// Relationships that still need review before an approval.
    pub(crate) fn relationship_gaps(&self, tx: &Tx, work: &Revision) -> Result<Vec<String>> {
        if work.content.relationship_assertions.is_empty() {
            return Ok(Vec::new());
        }
        let view = self.relationships(tx, work)?;
        Ok(work
            .content
            .relationship_assertions
            .iter()
            .zip(&view.items)
            .filter(|(item, state)| {
                item.standing()
                    && (item.review != RelationReview::Accepted
                        || state.evidence_state != EvidenceState::Current)
            })
            .map(|(item, _)| format!("RELATIONSHIP_REVIEW_REQUIRED:{}", item.assertion_id))
            .collect())
    }
}
