//! What a case contains. Every save is a complete, sealed revision.

use std::collections::HashSet;

use chrono::NaiveDate;
use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use traza_kit::{
    At, Check, Digest, Identifier, List, Note, Rule, Str, Text, choice, digest, rule, unchecked,
};

use crate::{
    assessment::Assessment, buyer::CommercialContext, escalation::Escalation,
    relationship::Relationship, renewal::RenewalReview,
};

type Checked = Result<(), Rule>;

choice! {
    /// What the case is about.
    pub enum Kind {
        Opportunity = "opportunity" => "Oportunidad",
        Shortlist = "shortlist" => "Proveedores",
        Relationship = "relationship" => "Contraparte",
        Market = "market" => "Mercado",
    }
}

choice! {
    pub enum Offering {
        Goods = "goods" => "Bienes",
        Service = "service" => "Servicios",
        Mixed = "mixed" => "Bienes y servicios",
    }
}

choice! {
    pub enum TaskStatus {
        Open = "open" => "Abierta",
        Done = "done" => "Hecha",
        Cancelled = "cancelled" => "Cancelada",
    }
}

choice! {
    pub enum Stage {
        Discovered = "discovered" => "Descubierta",
        Triage = "triage" => "En evaluación",
        Qualified = "qualified" => "Calificada",
        Pursuing = "pursuing" => "En curso",
        Won = "won" => "Ganada",
        Lost = "lost" => "Perdida",
        Closed = "closed" => "Cerrada",
        NeedsInformation = "needs_information" => "Falta información",
        NotRelevant = "not_relevant" => "No aplica",
    }
}

impl Stage {
    /// Stages a deal may move to next.
    pub const fn next(self) -> &'static [Self] {
        use Stage::{
            Closed, Discovered, Lost, NeedsInformation, NotRelevant, Pursuing, Qualified, Triage,
            Won,
        };
        match self {
            Discovered => &[Triage, NeedsInformation, NotRelevant, Closed],
            Triage => &[Qualified, NeedsInformation, NotRelevant, Closed],
            Qualified => &[Pursuing, NeedsInformation, NotRelevant, Closed],
            Pursuing => &[Won, Lost, Closed, NeedsInformation],
            NeedsInformation => &[Triage, Qualified, Pursuing, NotRelevant, Closed],
            Won | Lost | Closed | NotRelevant => &[Triage],
        }
    }

    /// Someone still has to act.
    pub const fn active(self) -> bool {
        !matches!(self, Self::Won | Self::Lost | Self::Closed | Self::NotRelevant)
    }

    /// Stages that rest on cited evidence.
    pub const fn cited(self) -> bool {
        matches!(self, Self::Qualified | Self::Pursuing)
    }
}

choice! {
    pub enum Identity {
        Observed = "source_observation" => "Solo lo dice la fuente",
        Unresolved = "unresolved" => "Sin resolver",
        Corroborated = "corroborated" => "Confirmada",
        Disputed = "disputed" => "En disputa",
    }
}

choice! {
    pub enum ShortlistStatus {
        Draft = "draft" => "En preparación",
        EvidenceRequested = "evidence_requested" => "Evidencia solicitada",
        Comparable = "comparable" => "Cotizaciones comparables",
        Selected = "selected" => "Proveedor elegido",
        Closed = "closed" => "Cerrada",
    }
}

choice! {
    pub enum Execution {
        NotRequested = "not_requested" => "Sin consultar",
        Queued = "queued" => "En espera",
        Running = "running" => "Consultando",
        Succeeded = "succeeded" => "Consultada",
        Partial = "partial" => "Consulta parcial",
        Failed = "failed" => "Falló",
        Cancelled = "cancelled" => "Cancelada",
    }
}

choice! {
    pub enum Outcome {
        NotChecked = "not_checked" => "Sin verificar",
        NoMatch = "no_match_within_scope" => "Sin coincidencias en la fuente",
        Candidate = "candidate_finding" => "Posible coincidencia",
        Unavailable = "unavailable" => "Fuente no disponible",
        Stale = "stale" => "Desactualizada",
        NotApplicable = "not_applicable" => "No aplica",
    }
}

impl Outcome {
    /// Someone can conclude from it, unlike from a source that failed or was never asked.
    pub const fn answers(self) -> bool {
        matches!(self, Self::NoMatch | Self::Candidate | Self::NotApplicable)
    }
}

choice! {
    pub enum Provenance {
        Official = "official_publication" => "Publicación oficial",
        Counterparty = "counterparty_declaration" => "Declaración de la contraparte",
        Customer = "customer_record" => "Registro propio",
        Licensed = "licensed_provider" => "Proveedor con licencia",
    }
}

choice! {
    pub enum Processing {
        Original = "original_observation" => "Dato original",
        Extracted = "extracted_value" => "Valor extraído",
        Calculated = "deterministic_calculation" => "Cálculo",
        Inference = "analyst_inference" => "Criterio de quien analiza",
    }
}

choice! {
    pub enum Review {
        Unreviewed = "unreviewed" => "Sin revisar",
        Accepted = "accepted" => "Aceptada",
        RejectedMatch = "rejected_match" => "Coincidencia descartada",
        Escalated = "escalated" => "Escalada",
        NeedsInformation = "needs_information" => "Falta información",
    }
}

impl Review {
    pub const fn settled(self) -> bool {
        matches!(self, Self::Accepted | Self::RejectedMatch)
    }
}

choice! {
    pub enum Disposition {
        Pending = "pending" => "Pendiente",
        NeedsInformation = "needs_information" => "Falta información",
        Conditional = "conditionally_approved" => "Aprobada con condiciones",
        Approved = "approved" => "Aprobada",
        Declined = "declined" => "Rechazada",
        Expired = "expired" => "Vencida",
    }
}

impl Disposition {
    pub const fn approval(self) -> bool {
        matches!(self, Self::Approved | Self::Conditional)
    }
}

choice! {
    pub enum EvidenceKind {
        Procurement = "procurement" => "Contratación pública",
        Directory = "directory" => "Directorio de empresas",
        Screening = "screening" => "Listas de sanciones",
        Market = "market" => "Mercado",
        Survey = "survey" => "Encuesta",
        Scenario = "scenario" => "Escenario",
        Policy = "policy" => "Política",
        PrivateList = "private_list" => "Lista propia",
        Investigation = "investigation" => "Investigación",
    }
}

fn colombia() -> Str<2, 100> {
    Str::clip("Colombia")
}

fn goods() -> Offering {
    Offering::Goods
}

fn yes() -> bool {
    true
}

/// The question a case answers and its limits.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Scope {
    pub question: Text,
    #[serde(default = "colombia")]
    pub jurisdiction: Str<2, 100>,
    #[serde(default)]
    pub relationship: Str<0, 300>,
    #[serde(default)]
    pub activity: Str<0, 300>,
    pub geography: Str<1, 300>,
    pub as_of: NaiveDate,
    #[serde(default = "goods")]
    pub offering_kind: Offering,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub commercial_context: Option<CommercialContext>,
    #[serde(default)]
    pub specification: Str<0, 5000>,
    #[serde(default)]
    pub policy_name: Str<0, 200>,
    #[serde(default)]
    pub policy_version: Str<0, 256>,
}

impl Scope {
    pub fn new(question: Text, geography: Str<1, 300>, as_of: NaiveDate) -> Self {
        Self {
            question,
            jurisdiction: colombia(),
            relationship: Str::default(),
            activity: Str::default(),
            geography,
            as_of,
            offering_kind: Offering::Goods,
            commercial_context: None,
            specification: Str::default(),
            policy_name: Str::default(),
            policy_version: Str::default(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Task {
    pub task_id: Identifier,
    pub title: Text,
    pub owner: Identifier,
    #[serde(default)]
    pub due_date: Option<NaiveDate>,
    #[serde(default = "open")]
    pub status: TaskStatus,
    #[serde(default)]
    pub receipt: Note,
    #[serde(default)]
    pub evidence_ids: List<Identifier, 20>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub escalation: Option<Escalation>,
}

fn open() -> TaskStatus {
    TaskStatus::Open
}

impl Task {
    pub fn new(id: Identifier, title: Text, owner: Identifier) -> Self {
        Self {
            task_id: id,
            title,
            owner,
            due_date: None,
            status: TaskStatus::Open,
            receipt: Note::default(),
            evidence_ids: List::default(),
            escalation: None,
        }
    }
}

impl Check for Task {
    fn check(&self) -> Checked {
        let closed = self.status != TaskStatus::Open;
        rule!(!closed || !self.receipt.is_empty(), "TASK_COMPLETION_RECEIPT_REQUIRED", "receipt");
        Ok(())
    }
}

/// Where a commercial opportunity stands and why.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Qualification {
    #[serde(default = "discovered")]
    pub status: Stage,
    #[serde(default)]
    pub fit_reasons: Note,
    #[serde(default)]
    pub exclusions: Note,
    #[serde(default)]
    pub missing_evidence: Note,
    #[serde(default)]
    pub rationale: Note,
    #[serde(default)]
    pub next_action: Str<0, 1000>,
    #[serde(default)]
    pub due_date: Option<NaiveDate>,
    #[serde(default)]
    pub win_receipt: Note,
}

fn discovered() -> Stage {
    Stage::Discovered
}

impl Default for Qualification {
    fn default() -> Self {
        Self {
            status: Stage::Discovered,
            fit_reasons: Note::default(),
            exclusions: Note::default(),
            missing_evidence: Note::default(),
            rationale: Note::default(),
            next_action: Str::default(),
            due_date: None,
            win_receipt: Note::default(),
        }
    }
}

impl Qualification {
    /// Sends the deal back because what supported it changed.
    pub(crate) fn unsettle(&mut self, why: &str) {
        if self.status.cited() {
            self.status = Stage::NeedsInformation;
            self.rationale = Note::clip(why);
        }
    }
}

impl Check for Qualification {
    fn check(&self) -> Checked {
        rule!(
            self.status == Stage::Discovered || !self.rationale.is_empty(),
            "QUALIFICATION_RATIONALE_REQUIRED",
            "rationale"
        );
        rule!(
            !self.status.cited() || !(self.fit_reasons.is_empty() || self.next_action.is_empty()),
            "QUALIFICATION_FIT_AND_ACTION_REQUIRED",
            "fit_reasons"
        );
        rule!(
            self.status != Stage::Won || !self.win_receipt.is_empty(),
            "CUSTOMER_WIN_RECEIPT_REQUIRED",
            "win_receipt"
        );
        Ok(())
    }
}

/// Exact decimal amount. Written as text so no digit is lost.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize)]
#[serde(transparent)]
pub struct Amount(#[serde(with = "rust_decimal::serde::str")] pub Decimal);

impl<'de> Deserialize<'de> for Amount {
    fn deserialize<D: serde::Deserializer<'de>>(source: D) -> Result<Self, D::Error> {
        use serde::de::Error;
        let text = match Value::deserialize(source)? {
            Value::String(text) => text,
            Value::Number(number) => number.to_string(),
            _ => return Err(D::Error::custom("AMOUNT_INVALID")),
        };
        let amount: Decimal =
            text.trim().parse().map_err(|_| D::Error::custom("AMOUNT_INVALID"))?;
        if amount.scale() > 6 { Err(D::Error::custom("AMOUNT_INVALID")) } else { Ok(Self(amount)) }
    }
}

/// A price received by the workspace. Traza never finds or estimates quotes.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Quote {
    #[serde(default = "customer_record")]
    pub origin: Str<1, 40>,
    pub receipt: Text,
    pub currency: Str<3, 3>,
    pub quantity: Amount,
    pub unit: Str<1, 80>,
    pub total: Amount,
    pub tax_basis: Str<1, 200>,
    pub delivery_basis: Str<1, 300>,
    pub incoterm: Str<1, 80>,
    pub quoted_on: NaiveDate,
    pub valid_until: NaiveDate,
}

fn customer_record() -> Str<1, 40> {
    Str::clip("customer_record")
}

impl Check for Quote {
    fn check(&self) -> Checked {
        rule!(self.origin == "customer_record", "QUOTE_ORIGIN_INVALID", "origin");
        rule!(
            self.currency.bytes().all(|b| b.is_ascii_uppercase()),
            "QUOTE_CURRENCY_INVALID",
            "currency"
        );
        rule!(self.quantity.0 > Decimal::ZERO, "QUOTE_QUANTITY_INVALID", "quantity");
        rule!(self.total.0 >= Decimal::ZERO, "QUOTE_TOTAL_INVALID", "total");
        rule!(self.valid_until >= self.quoted_on, "QUOTE_VALIDITY_INVALID", "valid_until");
        Ok(())
    }
}

/// What is known about one candidate supplier.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Candidate {
    pub evidence_id: Identifier,
    #[serde(default = "observed")]
    pub identity: Identity,
    #[serde(default)]
    pub identity_receipt: Note,
    #[serde(default)]
    pub capability: Note,
    #[serde(default)]
    pub capability_receipt: Note,
    #[serde(default)]
    pub operating_site: Str<0, 500>,
    #[serde(default)]
    pub certificate_holder: Str<0, 300>,
    #[serde(default)]
    pub certificate_scope: Str<0, 1000>,
    #[serde(default)]
    pub certificate_expiry: Option<NaiveDate>,
    #[serde(default)]
    pub certificate_receipt: Note,
    #[serde(default)]
    pub delivery_evidence: Note,
    #[serde(default)]
    pub unknowns: Note,
    #[serde(default)]
    pub quote: Option<Quote>,
}

fn observed() -> Identity {
    Identity::Observed
}

impl Candidate {
    pub fn new(evidence_id: Identifier) -> Self {
        Self {
            evidence_id,
            identity: Identity::Observed,
            identity_receipt: Note::default(),
            capability: Note::default(),
            capability_receipt: Note::default(),
            operating_site: Str::default(),
            certificate_holder: Str::default(),
            certificate_scope: Str::default(),
            certificate_expiry: None,
            certificate_receipt: Note::default(),
            delivery_evidence: Note::default(),
            unknowns: Note::default(),
            quote: None,
        }
    }
}

impl Check for Candidate {
    fn check(&self) -> Checked {
        rule!(
            self.identity != Identity::Corroborated || !self.identity_receipt.is_empty(),
            "IDENTITY_CORROBORATION_RECEIPT_REQUIRED",
            "identity_receipt"
        );
        rule!(
            self.capability.is_empty() || !self.capability_receipt.is_empty(),
            "CAPABILITY_RECEIPT_REQUIRED",
            "capability_receipt"
        );
        rule!(
            self.certificate_scope.is_empty()
                || !(self.certificate_holder.is_empty()
                    || self.certificate_expiry.is_none()
                    || self.certificate_receipt.is_empty()),
            "CERTIFICATE_SCOPE_RECEIPT_REQUIRED",
            "certificate_receipt"
        );
        self.quote.check()
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Shortlist {
    #[serde(default = "draft")]
    pub status: ShortlistStatus,
    #[serde(default)]
    pub candidates: List<Candidate, 10>,
    #[serde(default)]
    pub selected_id: Option<Identifier>,
    #[serde(default)]
    pub rationale: Note,
}

fn draft() -> ShortlistStatus {
    ShortlistStatus::Draft
}

impl Check for Shortlist {
    fn check(&self) -> Checked {
        self.candidates.check()?;
        let ids: HashSet<_> = self.candidates.iter().map(|c| &c.evidence_id).collect();
        rule!(ids.len() == self.candidates.len(), "SHORTLIST_DUPLICATE", "candidates");
        rule!(
            self.selected_id.as_ref().is_none_or(|id| ids.contains(id)),
            "SHORTLIST_SELECTION_INVALID",
            "selected_id"
        );
        let reasoned = !self.rationale.is_empty();
        rule!(
            self.status != ShortlistStatus::Selected || (self.selected_id.is_some() && reasoned),
            "SHORTLIST_SELECTION_REASON_REQUIRED",
            "rationale"
        );
        rule!(
            self.status != ShortlistStatus::Closed || reasoned,
            "SHORTLIST_CLOSURE_REASON_REQUIRED",
            "rationale"
        );
        Ok(())
    }
}

/// One thing to verify about a counterparty.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReviewCheck {
    pub check_id: Identifier,
    pub label: Text,
    #[serde(default = "yes")]
    pub required: bool,
    #[serde(default = "not_requested")]
    pub execution: Execution,
    #[serde(default = "unresolved")]
    pub identity: Identity,
    #[serde(default = "not_checked")]
    pub outcome: Outcome,
    #[serde(default = "customer")]
    pub provenance: Provenance,
    #[serde(default = "inference")]
    pub processing: Processing,
    #[serde(default = "unreviewed")]
    pub review: Review,
    #[serde(default)]
    pub evidence_ids: List<Identifier, 20>,
    #[serde(default)]
    pub receipt: Note,
    #[serde(default)]
    pub rationale: Note,
    #[serde(default)]
    pub valid_until: Option<NaiveDate>,
}

fn not_requested() -> Execution {
    Execution::NotRequested
}
fn unresolved() -> Identity {
    Identity::Unresolved
}
fn not_checked() -> Outcome {
    Outcome::NotChecked
}
fn customer() -> Provenance {
    Provenance::Customer
}
fn inference() -> Processing {
    Processing::Inference
}
fn unreviewed() -> Review {
    Review::Unreviewed
}

impl ReviewCheck {
    pub fn new(check_id: Identifier, label: Text, required: bool) -> Self {
        Self {
            check_id,
            label,
            required,
            execution: Execution::NotRequested,
            identity: Identity::Unresolved,
            outcome: Outcome::NotChecked,
            provenance: Provenance::Customer,
            processing: Processing::Inference,
            review: Review::Unreviewed,
            evidence_ids: List::default(),
            receipt: Note::default(),
            rationale: Note::default(),
            valid_until: None,
        }
    }

    /// The source gave an answer that a person can judge.
    pub fn conclusive(&self) -> bool {
        self.execution == Execution::Succeeded && self.outcome.answers()
    }

    /// Someone has to look at a possible match.
    pub fn open_finding(&self) -> bool {
        self.outcome == Outcome::Candidate && !self.review.settled()
    }
}

impl Check for ReviewCheck {
    fn check(&self) -> Checked {
        rule!(
            !self.review.settled() || !(self.receipt.is_empty() || self.rationale.is_empty()),
            "CHECK_REVIEW_RECEIPT_REQUIRED",
            "receipt"
        );
        rule!(
            self.outcome != Outcome::NoMatch
                || (self.execution == Execution::Succeeded && !self.evidence_ids.is_empty()),
            "NO_MATCH_REQUIRES_SUCCESSFUL_EVIDENCE",
            "outcome"
        );
        rule!(
            self.provenance != Provenance::Official || !self.evidence_ids.is_empty(),
            "OFFICIAL_PROVENANCE_REQUIRES_SOURCE_EVIDENCE",
            "provenance"
        );
        Ok(())
    }
}

/// An option that was considered and not chosen.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Alternative {
    pub option: Str<1, 300>,
    pub rationale: Text,
    pub rejected_reason: Text,
}

/// Early revisions kept alternatives as free text. That text is only ever carried forward.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(untagged)]
pub enum Alternatives {
    Listed(List<Alternative, 10>),
    Text(Note),
}

impl Default for Alternatives {
    fn default() -> Self {
        Self::Listed(List::default())
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Decision {
    #[serde(default = "pending")]
    pub disposition: Disposition,
    #[serde(default)]
    pub rationale: Note,
    #[serde(default)]
    pub alternatives: Alternatives,
    #[serde(default)]
    pub conditions: Note,
    #[serde(default)]
    pub expires_on: Option<NaiveDate>,
}

fn pending() -> Disposition {
    Disposition::Pending
}

impl Default for Decision {
    fn default() -> Self {
        Self {
            disposition: Disposition::Pending,
            rationale: Note::default(),
            alternatives: Alternatives::default(),
            conditions: Note::default(),
            expires_on: None,
        }
    }
}

impl Decision {
    /// An approval lapses on its expiry day.
    pub fn lapsed(&self, today: NaiveDate) -> bool {
        self.disposition.approval() && self.expires_on.is_some_and(|end| end <= today)
    }

    /// An approval that has not reached its end date.
    pub fn in_force(&self, today: NaiveDate) -> bool {
        self.disposition.approval() && !self.lapsed(today)
    }
}

impl Check for Decision {
    fn check(&self) -> Checked {
        rule!(
            self.disposition == Disposition::Pending || !self.rationale.is_empty(),
            "DECISION_RATIONALE_REQUIRED",
            "rationale"
        );
        rule!(
            self.disposition != Disposition::Conditional
                || (!self.conditions.is_empty() && self.expires_on.is_some()),
            "CONDITIONAL_APPROVAL_EXPIRY_REQUIRED",
            "expires_on"
        );
        if let Alternatives::Listed(items) = &self.alternatives {
            let options: HashSet<_> = items.iter().map(|a| a.option.to_lowercase()).collect();
            rule!(options.len() == items.len(), "DECISION_ALTERNATIVE_DUPLICATE", "alternatives");
        }
        Ok(())
    }
}

/// Everything a person can edit in a case.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Content {
    #[serde(default, skip_serializing_if = "empty")]
    pub relationship_assertions: List<Relationship, 20>,
    #[serde(default, skip_serializing_if = "empty")]
    pub renewal_reviews: List<RenewalReview, 10>,
    #[serde(default, skip_serializing_if = "empty")]
    pub commercial_assessments: List<Assessment, 20>,
    pub owner: Identifier,
    pub scope: Scope,
    #[serde(default)]
    pub qualification: Option<Qualification>,
    #[serde(default)]
    pub shortlist: Option<Shortlist>,
    #[serde(default)]
    pub checks: List<ReviewCheck, 40>,
    #[serde(default)]
    pub decision: Decision,
    #[serde(default)]
    pub tasks: List<Task, 100>,
    #[serde(default)]
    pub tags: List<Str<1, 80>, 20>,
    #[serde(default)]
    pub note: Note,
}

fn empty<T, const N: usize>(list: &List<T, N>) -> bool {
    list.is_empty()
}

impl Content {
    pub fn new(owner: Identifier, scope: Scope) -> Self {
        Self {
            relationship_assertions: List::default(),
            renewal_reviews: List::default(),
            commercial_assessments: List::default(),
            owner,
            scope,
            qualification: None,
            shortlist: None,
            checks: List::default(),
            decision: Decision::default(),
            tasks: List::default(),
            tags: List::default(),
            note: Note::default(),
        }
    }

    pub fn open_tasks(&self) -> impl Iterator<Item = &Task> {
        self.tasks.iter().filter(|task| task.status == TaskStatus::Open)
    }

    /// The review of a check that someone was asked for and has not answered.
    pub fn asked(&self, check: &str) -> Option<&Task> {
        self.review_task(check, TaskStatus::Open)
    }

    /// The same review once it was answered, until another one replaces it.
    pub fn answered(&self, check: &str) -> Option<&Task> {
        self.review_task(check, TaskStatus::Done)
    }

    fn review_task(&self, check: &str, status: TaskStatus) -> Option<&Task> {
        self.tasks.iter().find(|task| {
            task.status == status
                && task.escalation.as_ref().is_some_and(|asked| {
                    *asked.basis.check_id == *check && asked.superseded_by.is_none()
                })
        })
    }

    pub fn task(&self, id: &str) -> Option<&Task> {
        self.tasks.iter().find(|task| task.task_id == *id)
    }

    pub fn find_check(&self, id: &str) -> Option<&ReviewCheck> {
        self.checks.iter().find(|check| check.check_id == *id)
    }
}

impl Check for Content {
    fn check(&self) -> Checked {
        fn unique<'a>(ids: impl Iterator<Item = &'a str>) -> Checked {
            let mut seen = HashSet::new();
            for id in ids {
                rule!(seen.insert(id), "WORK_ITEM_DUPLICATE");
            }
            Ok(())
        }
        self.qualification.check()?;
        self.shortlist.check()?;
        self.checks.check()?;
        self.decision.check()?;
        self.tasks.check()?;
        unique(self.tasks.iter().map(|task| &*task.task_id))?;
        unique(self.checks.iter().map(|check| &*check.check_id))?;
        unique(self.commercial_assessments.iter().map(|item| &*item.assessment_id))?;
        unique(self.relationship_assertions.iter().map(|item| &*item.assertion_id))?;
        let mut renewals = HashSet::new();
        for item in &self.renewal_reviews {
            let selection = item.selection();
            rule!(
                renewals.insert((&*selection.evidence_id, &*selection.observation_id)),
                "WORK_ITEM_DUPLICATE"
            );
        }
        Ok(())
    }
}

/// An observation from a source, kept as it was when someone relied on it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Evidence {
    pub evidence_id: Identifier,
    pub kind: EvidenceKind,
    pub source_identity: Text,
    pub source_revision: Text,
    pub observed_at: At,
    pub complete: bool,
    pub payload: Map<String, Value>,
    pub sha256: Digest,
}

impl Evidence {
    /// Evidence whose identifier depends only on its kind and source identity, so a newer
    /// observation of the same thing replaces the older one.
    pub fn new(
        kind: EvidenceKind,
        identity: &str,
        revision: &str,
        payload: &impl Serialize,
        complete: bool,
        observed_at: At,
    ) -> traza_kit::Result<Self> {
        let id = format!("we-{}", digest(&(kind.as_str(), identity)));
        Self::with_id(&id, kind, identity, revision, payload, complete, observed_at)
    }

    pub fn with_id(
        id: &str,
        kind: EvidenceKind,
        identity: &str,
        revision: &str,
        payload: &impl Serialize,
        complete: bool,
        observed_at: At,
    ) -> traza_kit::Result<Self> {
        let Value::Object(payload) = serde_json::to_value(payload)? else {
            return Err(traza_kit::Error::internal("evidence must be an object"));
        };
        let sha256 = digest(&payload);
        let invalid = |code: &str| traza_kit::Error::internal(format!("evidence {id}: {code}"));
        Ok(Self {
            evidence_id: Identifier::new(id).map_err(invalid)?,
            kind,
            source_identity: Text::new(identity).map_err(invalid)?,
            source_revision: Text::new(revision).map_err(invalid)?,
            observed_at,
            complete,
            payload,
            sha256: Digest::new(sha256).map_err(invalid)?,
        })
    }

    /// Text at a JSON pointer of the payload.
    pub fn text(&self, name: &str) -> Option<&str> {
        self.payload.get(name).and_then(Value::as_str)
    }

    /// Status of a list lookup kept as evidence.
    pub fn list_status(&self) -> Option<&str> {
        self.payload.get("check")?.get("status")?.as_str()
    }

    /// Name to show for this evidence.
    pub fn title(&self) -> String {
        self.text("name")
            .or_else(|| self.payload.get("content")?.get("name")?.as_str())
            .or_else(|| self.payload.get("list")?.get("name")?.as_str())
            .or_else(|| self.payload.get("intent")?.get("title")?.as_str())
            .or_else(|| self.payload.get("request")?.get("title")?.as_str())
            .map_or_else(
                || match self.kind {
                    EvidenceKind::Screening => {
                        crate::screening::source_name(&self.source_identity).to_owned()
                    }
                    // What surveys say is about the words someone typed when they opened the case.
                    EvidenceKind::Survey => match self.text("query").filter(|q| !q.is_empty()) {
                        Some(query) => format!("Encuestas sobre {query}"),
                        None => "Encuestas del DANE".to_owned(),
                    },
                    _ => self.source_identity.to_string(),
                },
                str::to_owned,
            )
    }
}

/// One immutable version of a case.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Revision {
    pub case_id: Identifier,
    pub tenant_id: Identifier,
    pub kind: Kind,
    pub revision: i64,
    pub title: Text,
    pub content: Content,
    pub evidence: List<Evidence, 40>,
    pub updated_by: Identifier,
    pub updated_at: At,
    pub decision_by: Option<Identifier>,
    pub decision_at: Option<At>,
    pub previous_sha256: Option<Digest>,
    pub sha256: Digest,
    #[serde(default)]
    pub reopened_reason: Option<String>,
}

impl Revision {
    pub fn evidence(&self, id: &str) -> Option<&Evidence> {
        self.evidence.iter().find(|item| item.evidence_id == *id)
    }

    /// The single company a counterparty case is about.
    pub fn subject(&self) -> Option<&Evidence> {
        self.evidence.iter().find(|item| item.kind == EvidenceKind::Directory)
    }

    /// Short state for lists, taken from whatever this kind of case tracks.
    pub fn status(&self) -> (&'static str, &'static str) {
        if let Some(value) = &self.content.qualification {
            (value.status.as_str(), value.status.label())
        } else if let Some(value) = &self.content.shortlist {
            (value.status.as_str(), value.status.label())
        } else {
            let value = self.content.decision.disposition;
            (value.as_str(), value.label())
        }
    }

    pub fn summary(&self) -> Summary {
        Summary {
            case_id: self.case_id.clone(),
            kind: self.kind,
            title: self.title.clone(),
            revision: self.revision,
            owner: self.content.owner.clone(),
            status: self.status().0.into(),
            updated_at: self.updated_at,
            updated_by: self.updated_by.clone(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CreateWork {
    pub kind: Kind,
    pub title: Str<1, 200>,
    pub content: Content,
    #[serde(default)]
    pub opportunity_case_id: Option<Identifier>,
    #[serde(default)]
    pub candidate_ids: List<Identifier, 10>,
    #[serde(default)]
    pub market_query: Str<0, 120>,
    #[serde(default)]
    pub market_family: Str<0, 80>,
}

/// Identity of a company in the directory index.
pub fn is_candidate(id: &str) -> bool {
    id.strip_prefix("company-candidate-").is_some_and(|hash| Digest::new(hash).is_ok())
}

impl Check for CreateWork {
    fn check(&self) -> Checked {
        self.content.check()?;
        let ids: HashSet<_> = self.candidate_ids.iter().collect();
        let companies = matches!(self.kind, Kind::Shortlist | Kind::Relationship);
        rule!(self.candidate_ids.iter().all(|id| is_candidate(id)), "CANDIDATE_INVALID");
        rule!(ids.len() == self.candidate_ids.len(), "CANDIDATE_SELECTION_DUPLICATE");
        rule!(
            (self.kind == Kind::Opportunity) == self.opportunity_case_id.is_some(),
            "OPPORTUNITY_CASE_REQUIRED"
        );
        rule!(!companies || !ids.is_empty(), "EXPLICIT_CANDIDATE_REQUIRED");
        rule!(
            self.kind != Kind::Relationship || ids.len() == 1,
            "SINGLE_RELATIONSHIP_SUBJECT_REQUIRED"
        );
        rule!(companies || ids.is_empty(), "CANDIDATES_NOT_APPLICABLE");
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct UpdateWork {
    pub expected_revision: i64,
    pub content: Content,
}

impl Check for UpdateWork {
    fn check(&self) -> Checked {
        self.content.check()
    }
}

/// Any command that only needs to know which version the person was looking at.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AtRevision {
    pub expected_revision: i64,
}
unchecked!(AtRevision);

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Summary {
    pub case_id: Identifier,
    pub kind: Kind,
    pub title: Text,
    pub revision: i64,
    pub owner: Identifier,
    pub status: String,
    pub updated_at: At,
    pub updated_by: Identifier,
}

/// A responsibility that changed hands between two versions.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct OwnerChange {
    /// `case` or `task`.
    pub scope: String,
    pub task_id: Option<Identifier>,
    pub before: Identifier,
    pub after: Identifier,
}

pub fn owner_changes(before: Option<&Content>, after: &Content) -> Vec<OwnerChange> {
    let Some(before) = before else { return Vec::new() };
    let mut changes = Vec::new();
    if before.owner != after.owner {
        changes.push(OwnerChange {
            scope: "case".into(),
            task_id: None,
            before: before.owner.clone(),
            after: after.owner.clone(),
        });
    }
    for task in &after.tasks {
        if let Some(old) = before.task(&task.task_id).filter(|old| old.owner != task.owner) {
            changes.push(OwnerChange {
                scope: "task".into(),
                task_id: Some(task.task_id.clone()),
                before: old.owner.clone(),
                after: task.owner.clone(),
            });
        }
    }
    changes
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HistoryItem {
    #[serde(flatten)]
    pub summary: Summary,
    pub reopened_reason: Option<String>,
    pub owner_changes: Vec<OwnerChange>,
}

#[derive(Debug, Clone, Serialize)]
pub struct QuoteRank {
    pub evidence_id: Identifier,
    pub total: String,
    pub unit_price: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct QuoteComparison {
    pub comparable: bool,
    pub reasons: Vec<&'static str>,
    pub ranking: Vec<QuoteRank>,
}

/// Compares quotes only when they share currency, quantity, unit, taxes and delivery.
/// It never converts anything.
pub fn compare_quotes(shortlist: &Shortlist, as_of: NaiveDate) -> QuoteComparison {
    let quotes: Vec<_> = shortlist.candidates.iter().map(|c| c.quote.as_ref()).collect();
    let present: Vec<&Quote> = quotes.iter().flatten().copied().collect();
    let mut reasons = Vec::new();
    if quotes.len() < 2 {
        reasons.push("AT_LEAST_TWO_QUOTES_REQUIRED");
    }
    if present.len() < quotes.len() {
        reasons.push("QUOTE_MISSING");
    }
    if present.iter().any(|q| !(q.quoted_on..=q.valid_until).contains(&as_of)) {
        reasons.push("QUOTE_OUTSIDE_VALIDITY");
    }
    let bases: HashSet<_> = present
        .iter()
        .map(|q| (&q.currency, q.quantity, &q.unit, &q.tax_basis, &q.delivery_basis, &q.incoterm))
        .collect();
    if bases.len() != 1 {
        reasons.push("QUOTE_BASES_INCOMPATIBLE");
    }
    let mut ranking = Vec::new();
    if reasons.is_empty() {
        let mut priced: Vec<_> = shortlist
            .candidates
            .iter()
            .filter_map(|c| c.quote.as_ref().map(|quote| (quote, &c.evidence_id)))
            .collect();
        priced.sort_by(|a, b| (a.0.total, a.1).cmp(&(b.0.total, b.1)));
        ranking = priced
            .into_iter()
            .map(|(quote, id)| QuoteRank {
                evidence_id: id.clone(),
                total: quote.total.0.to_string(),
                unit_price: (quote.total.0 / quote.quantity.0).to_string(),
            })
            .collect();
    }
    QuoteComparison { comparable: reasons.is_empty(), reasons, ranking }
}

/// What is still missing before a counterparty can be approved.
pub fn approval_gaps(content: &Content, as_of: NaiveDate, has_policy: bool) -> Vec<String> {
    let scope = &content.scope;
    let mut gaps = Vec::new();
    if [&*scope.relationship, &*scope.activity, &*scope.policy_name, &*scope.policy_version]
        .iter()
        .any(|text| text.is_empty())
    {
        gaps.push("REVIEW_CONTEXT_INCOMPLETE".to_owned());
    }
    if content.checks.is_empty() || (!has_policy && !content.checks.iter().any(|c| c.required)) {
        gaps.push("REQUIRED_CHECK_POLICY_MISSING".to_owned());
    }
    for check in content.checks.iter().filter(|check| check.required) {
        let ready = check.conclusive()
            && check.identity == Identity::Corroborated
            && check.review.settled()
            && !check.receipt.is_empty()
            && check.valid_until.is_some_and(|end| end >= as_of);
        if !ready {
            gaps.push(check.check_id.to_string());
        }
    }
    gaps
}
