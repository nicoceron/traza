//! Looks at a signed contract again to plan for its possible renewal. It never claims that a
//! renewal or a new tender exists.

use chrono::{NaiveDate, NaiveDateTime, TimeDelta};
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::{Key, Tx};
use traza_kit::{
    At, Check, Digest, Error, Identifier, Result, Rule, Str, canonical, choice, digest, rule,
};

use crate::{
    Cases, Draft,
    buyer::{Observation, OpportunityEvidence, Phase},
    work::{Decision, EvidenceKind, Kind, Revision},
};

pub const DATASET: &str = "jbjy-vk9h";

/// Time a person has to save the review of what they were shown.
const PROOF_LIFE: TimeDelta = TimeDelta::days(1);

const LIMITS: [&str; 5] = [
    "Hipótesis de planificación sin confirmar; no anuncia renovación ni licitación abierta.",
    "La publicación consultada puede no reflejar las últimas modificaciones en SECOP.",
    "El estado se conserva literalmente; no se interpreta vigencia ni elegibilidad.",
    "Fecha y horizonte son supuestos del usuario; comparación por días, sin plazo legal.",
    "Revisar el contrato oficial, sus modificaciones y futuros avisos antes de perseguirlo.",
];

/// The four fields that name one exact contract in the source.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ContractIdentity {
    pub source_row_id: String,
    pub record_id: String,
    pub buyer_identifier: String,
    pub buyer_name: String,
}

impl ContractIdentity {
    pub fn of(row: &Observation) -> Option<Self> {
        let literal = |text: &str| {
            (!text.trim().is_empty() && !text.contains(char::is_control)).then(|| text.to_owned())
        };
        Some(Self {
            source_row_id: literal(&row.source_row_id)?,
            record_id: literal(&row.record_id)?,
            buyer_identifier: literal(row.buyer_identifier.as_deref()?)?,
            buyer_name: literal(&row.buyer_name)?,
        })
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SourceAnswer {
    pub url: String,
    pub status: u16,
    pub retrieved_at: String,
    pub body_sha256: Digest,
    pub size_bytes: u64,
}

/// The contract as published now, with proof of where it was read.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Revalidation {
    pub schema_version: String,
    pub proof_id: String,
    pub dataset_id: String,
    pub identity: ContractIdentity,
    pub row: Observation,
    pub row_sha256: Digest,
    pub source_updated_at: String,
    pub source_revision: String,
    pub schema_sha256: Digest,
    pub query_sha256: Digest,
    pub responses: Vec<SourceAnswer>,
}

impl Revalidation {
    /// Names the proof by its content.
    pub fn seal(mut self) -> Result<Self> {
        let mut raw = serde_json::to_value(&self)?;
        if let Some(object) = raw.as_object_mut() {
            object.remove("proof_id");
        }
        self.proof_id = format!("cr-{}", digest(&raw));
        Ok(self)
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Selection {
    pub expected_revision: i64,
    pub work_sha256: Digest,
    pub evidence_id: Identifier,
    pub evidence_sha256: Digest,
    pub observation_id: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RenewalRequest {
    pub selection: Selection,
    pub planning_date: NaiveDate,
    pub horizon_days: i64,
}

impl Check for RenewalRequest {
    fn check(&self) -> Result<(), Rule> {
        rule!(
            (1..=3660).contains(&self.horizon_days),
            "RENEWAL_RULE_INPUT_INVALID",
            "horizon_days"
        );
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SaveRenewal {
    pub selection: Selection,
    pub planning_date: NaiveDate,
    pub horizon_days: i64,
    pub proof_id: String,
    pub preview_sha256: Digest,
    pub rationale: Str<1, 4000>,
}

impl SaveRenewal {
    pub fn request(&self) -> RenewalRequest {
        RenewalRequest {
            selection: self.selection.clone(),
            planning_date: self.planning_date,
            horizon_days: self.horizon_days,
        }
    }
}

impl Check for SaveRenewal {
    fn check(&self) -> Result<(), Rule> {
        self.request().check()
    }
}

choice! {
    pub enum RenewalOutcome {
        Potential = "review_potential_renewal" => "Vale la pena mirarlo",
        Outside = "outside_planning_window" => "Fuera del plazo que elegiste",
        Insufficient = "insufficient_evidence" => "Faltan datos para saberlo",
    }
}

choice! {
    pub enum RenewalReason {
        InWindow = "end_in_window" => "El contrato termina dentro del plazo",
        Before = "end_before_window" => "El contrato ya terminó",
        After = "end_after_window" => "El contrato termina después del plazo",
        EndMissing = "end_missing" => "La fuente no trae fecha de terminación",
        EndInvalid = "end_invalid" => "La fecha de terminación no se entiende",
        SignatureMissing = "signature_missing" => "La fuente no trae fecha de firma",
        SignatureInvalid = "signature_invalid" => "La fecha de firma no se entiende",
        StatusMissing = "status_missing" => "La fuente no trae el estado",
        Reversed = "end_before_signature" => "La terminación es anterior a la firma",
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Evaluation {
    pub rule: String,
    pub outcome: RenewalOutcome,
    pub reason: RenewalReason,
    pub end_calendar_date: Option<NaiveDate>,
    pub signature_calendar_date: Option<NaiveDate>,
    pub days_to_published_end: Option<i64>,
    pub opening: String,
    pub renewal: String,
}

fn calendar(value: &str) -> Option<NaiveDate> {
    NaiveDateTime::parse_from_str(value, "%Y-%m-%dT%H:%M:%S%.f").ok().map(|value| value.date())
}

pub fn evaluate(row: &Observation, planning: NaiveDate, horizon: i64) -> Evaluation {
    let text = |value: &Option<String>| value.clone().filter(|text| !text.trim().is_empty());
    let end = text(&row.end_date).as_deref().and_then(calendar);
    let signature = text(&row.reference_date).as_deref().and_then(calendar);
    let mut days = None;
    let reason = if text(&row.end_date).is_none() {
        RenewalReason::EndMissing
    } else if let Some(end) = end {
        if text(&row.reference_date).is_none() {
            RenewalReason::SignatureMissing
        } else if signature.is_none() {
            RenewalReason::SignatureInvalid
        } else if text(&row.source_status).is_none() {
            RenewalReason::StatusMissing
        } else if signature.is_some_and(|signature| end < signature) {
            RenewalReason::Reversed
        } else {
            let left = (end - planning).num_days();
            days = Some(left);
            match left {
                i64::MIN..0 => RenewalReason::Before,
                left if left > horizon => RenewalReason::After,
                _ => RenewalReason::InWindow,
            }
        }
    } else {
        RenewalReason::EndInvalid
    };
    let outcome = match reason {
        RenewalReason::InWindow => RenewalOutcome::Potential,
        RenewalReason::Before | RenewalReason::After => RenewalOutcome::Outside,
        _ => RenewalOutcome::Insufficient,
    };
    Evaluation {
        rule: "contract-renewal-review/1".into(),
        outcome,
        reason,
        end_calendar_date: end,
        signature_calendar_date: signature,
        days_to_published_end: days,
        opening: "not_established".into(),
        renewal: "unconfirmed".into(),
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Preview {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub principal_id: Identifier,
    pub case_id: Identifier,
    pub request: RenewalRequest,
    pub proof: Revalidation,
    pub evaluation: Evaluation,
    pub limitations: Vec<String>,
    pub sha256: Digest,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RenewalReview {
    pub schema_version: String,
    pub preview: Preview,
    pub rationale: Str<1, 4000>,
    pub recorded_at: At,
    pub sha256: Digest,
}

impl RenewalReview {
    pub fn selection(&self) -> &Selection {
        &self.preview.request.selection
    }
}

impl Cases {
    /// The contract a renewal review is about, checked against the case.
    pub fn renewal_contract(
        &self,
        tx: &Tx,
        case: &str,
        request: &RenewalRequest,
    ) -> Result<(Revision, ContractIdentity)> {
        tx.require("entity:read")?;
        let work = self.get(tx, case, None)?;
        let chosen = &request.selection;
        crate::same_version(work.revision, chosen.expected_revision)?;
        if work.sha256 != chosen.work_sha256 {
            return Err(Error::conflict(
                "RENEWAL_WORK_CHANGED",
                "El caso cambió. Ábrelo de nuevo.",
            ));
        }
        if work.kind != Kind::Opportunity {
            return Err(Error::invalid(
                "RENEWAL_CASE_INVALID",
                "La renovación se revisa desde una oportunidad guardada.",
            ));
        }
        let refused = || {
            Error::invalid("RENEWAL_SELECTION_INVALID", "Elige un contrato guardado en este caso.")
        };
        let evidence = work
            .evidence(&chosen.evidence_id)
            .filter(|item| {
                item.kind == EvidenceKind::Procurement && item.sha256 == chosen.evidence_sha256
            })
            .ok_or_else(refused)?;
        if self.blocked(tx, &work)?.contains(evidence.evidence_id.as_str()) {
            return Err(Error::unavailable(
                "SOURCE_UNAVAILABLE",
                "La fuente de contratos está en pausa.",
            ));
        }
        let packet = OpportunityEvidence::read(evidence)?;
        let row = packet
            .chosen()
            .find(|row| row.observation_id == chosen.observation_id)
            .filter(|_| {
                packet.snapshot.scope.stage == Phase::Contracts && packet.case_id == *work.case_id
            })
            .ok_or_else(refused)?;
        let identity = ContractIdentity::of(row).ok_or_else(|| {
            Error::invalid(
                "RENEWAL_IDENTITY_UNRESOLVED",
                "Al contrato guardado le faltan datos para ubicarlo de nuevo.",
            )
        })?;
        Ok((work, identity))
    }

    /// Keeps what the source answered for the person who is about to read it.
    pub(crate) fn keep_proof(&self, tx: &Tx, proof: &Revalidation) -> Result<()> {
        tx.require("case:read")?;
        tx.run("DELETE FROM work_contract_proof WHERE created_at < ?", [tx.now() - PROOF_LIFE])?;
        tx.run(
            "INSERT OR IGNORE INTO work_contract_proof VALUES (?, ?, ?, ?, ?)",
            (tx.tenant()?, tx.principal_id()?, &proof.proof_id, tx.now(), canonical(proof)),
        )?;
        Ok(())
    }

    pub(crate) fn kept_proof(&self, tx: &Tx, proof: &str) -> Result<Revalidation> {
        tx.doc(
            "SELECT payload_json FROM work_contract_proof
             WHERE tenant_id = ? AND principal_id = ? AND proof_id = ? AND created_at >= ?",
            (tx.tenant()?, tx.principal_id()?, proof, tx.now() - PROOF_LIFE),
        )?
        .ok_or_else(|| {
            Error::missing(
                "BUYER_CONTRACT_PROOF_NOT_FOUND",
                "Esa consulta del contrato ya no está. Consúltalo de nuevo antes de guardar.",
            )
        })
    }

    pub fn preview_renewal(
        &self,
        tx: &Tx,
        case: &str,
        request: &RenewalRequest,
        proof: Revalidation,
    ) -> Result<Preview> {
        let (work, identity) = self.renewal_contract(tx, case, request)?;
        if proof.identity != identity {
            return Err(Error::invalid(
                "RENEWAL_IDENTITY_UNRESOLVED",
                "La fuente ya no publica el mismo contrato.",
            ));
        }
        let evaluation = evaluate(&proof.row, request.planning_date, request.horizon_days);
        crate::seal(&json!({
            "schema_version": "renewal-review-preview/1",
            "tenant_id": work.tenant_id,
            "principal_id": tx.principal_id()?,
            "case_id": work.case_id,
            "request": request,
            "proof": proof,
            "evaluation": evaluation,
            "limitations": LIMITS,
        }))
    }

    pub fn save_renewal(
        &self,
        tx: &Tx,
        case: &str,
        body: &SaveRenewal,
        proof: Revalidation,
        key: &Key,
    ) -> Result<Revision> {
        tx.require("case:write")?;
        let request = crate::request_hash(&format!("renewal-review:{case}"), body);
        if let Some(done) = self.operation(tx, key, &request)? {
            return Ok(done);
        }
        let proof_id = proof.proof_id.clone();
        let preview = self.preview_renewal(tx, case, &body.request(), proof)?;
        if preview.sha256 != body.preview_sha256 || proof_id != body.proof_id {
            return Err(Error::conflict(
                "RENEWAL_PREVIEW_CHANGED",
                "El contrato cambió desde que lo revisaste. Míralo de nuevo.",
            ));
        }
        let prior = self.get(tx, case, None)?;
        let review: RenewalReview = crate::seal(&json!({
            "schema_version": "renewal-review/1",
            "preview": preview,
            "rationale": body.rationale,
            "recorded_at": tx.now(),
        }))?;
        let mut draft = Draft::from(&prior);
        let list = &mut draft.content.renewal_reviews;
        list.retain(|old| {
            let old = old.selection();
            (&old.evidence_id, &old.observation_id)
                != (&body.selection.evidence_id, &body.selection.observation_id)
        });
        list.try_push(review).map_err(|_| {
            Error::invalid(
                "RENEWAL_REVIEW_LIMIT",
                "Un caso guarda hasta diez contratos en revisión.",
            )
        })?;
        draft.content.decision = Decision::default();
        if let Some(qualification) = &mut draft.content.qualification {
            qualification
                .unsettle("Cambió la hipótesis de renovación; requiere revisar la calificación.");
        }
        draft.reopened = Some("RENEWAL_REVIEW_CHANGED".into());
        self.append(tx, &prior, draft, key, &request)
    }
}
