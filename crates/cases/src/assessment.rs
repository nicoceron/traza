//! A person's judgement that a product or a certificate fits, backed by exact quotes.

use std::collections::HashSet;

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::Tx;
use traza_kit::{
    At, Check, Digest, Error, Identifier, List, Result, Rule, Str, Text, choice, digest, rule,
};

use crate::{
    Cases,
    citation::{Bound, Citation, Standing},
    work::{EvidenceKind, Kind, Revision},
};

choice! {
    pub enum AssessmentKind {
        Fit = "specification_fit" => "Lo que ofreces cumple lo pedido",
        Certificate = "certificate_scope" => "El certificado cubre lo pedido",
    }
}

choice! {
    pub enum Conclusion {
        Supported = "supported" => "Sí, con soporte",
        Contradicted = "contradicted" => "No, la evidencia lo contradice",
        Unknown = "unknown" => "No se sabe",
    }
}

choice! {
    pub enum Coverage {
        Within = "within_scope" => "Cubre",
        Outside = "outside_scope" => "No cubre",
        Unknown = "unknown" => "No se sabe",
    }
}

choice! {
    pub enum CertificateKind {
        Supplier = "supplier_certificate" => "Certificado del proveedor",
        Issuer = "issuer_accreditation" => "Acreditación de quien certifica",
    }
}

choice! {
    pub enum Status {
        Current = "current_human_assessment" => "Vigente",
        ScopeChanged = "scope_changed" => "Cambió el alcance",
        EvidenceChanged = "evidence_changed" => "Cambió la evidencia",
        EvidenceUnavailable = "evidence_unavailable" => "La evidencia no está disponible",
        Expired = "expired" => "Certificado vencido",
        NotYetValid = "not_yet_valid" => "Certificado aún no vigente",
        IssuerOnly = "issuer_only" => "Solo acredita a quien certifica",
        Unknown = "unknown" => "Sin conclusión",
        Contradicted = "contradicted" => "Contradicho",
    }
}

/// One thing a certificate must cover.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Dimension {
    pub target: Str<1, 5000>,
    #[serde(default)]
    pub observed: Str<0, 1000>,
    #[serde(default = "unknown")]
    pub coverage: Coverage,
    #[serde(default)]
    pub citation_indexes: List<usize, 4>,
}

fn unknown() -> Coverage {
    Coverage::Unknown
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Certificate {
    pub document_kind: CertificateKind,
    pub issuer: Text,
    pub holder: Dimension,
    pub activity: Dimension,
    pub site: Dimension,
    pub product: Dimension,
    #[serde(default)]
    pub valid_from: Option<NaiveDate>,
    #[serde(default)]
    pub valid_until: Option<NaiveDate>,
}

impl Certificate {
    pub fn dimensions(&self) -> [(&'static str, &Dimension); 4] {
        [
            ("Titular", &self.holder),
            ("Actividad", &self.activity),
            ("Sede", &self.site),
            ("Producto", &self.product),
        ]
    }
}

impl Check for Certificate {
    fn check(&self) -> Result<(), Rule> {
        if let (Some(from), Some(until)) = (self.valid_from, self.valid_until) {
            rule!(until >= from, "CERTIFICATE_DATES_INVALID", "valid_until");
        }
        for (_, dimension) in self.dimensions() {
            rule!(
                dimension.coverage == Coverage::Unknown
                    || !(dimension.observed.is_empty() || dimension.citation_indexes.is_empty()),
                "CERTIFICATE_DIMENSION_CITATION_REQUIRED"
            );
            let unique: HashSet<_> = dimension.citation_indexes.iter().collect();
            rule!(
                unique.len() == dimension.citation_indexes.len(),
                "COMMERCIAL_CITATION_DUPLICATE"
            );
        }
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RecordAssessment {
    pub expected_revision: i64,
    pub assessment_id: Identifier,
    pub kind: AssessmentKind,
    #[serde(default)]
    pub candidate_evidence_id: Option<Identifier>,
    pub requirement: Text,
    pub conclusion: Conclusion,
    pub rationale: Str<10, 2000>,
    #[serde(default)]
    pub citations: List<Citation, 4>,
    #[serde(default)]
    pub certificate: Option<Certificate>,
}

impl Check for RecordAssessment {
    fn check(&self) -> Result<(), Rule> {
        self.citations.check()?;
        self.certificate.check()?;
        let certified = self.kind == AssessmentKind::Certificate;
        rule!(certified == self.certificate.is_some(), "COMMERCIAL_KIND_SCOPE_INVALID");
        rule!(!certified || self.candidate_evidence_id.is_some(), "CERTIFICATE_CANDIDATE_REQUIRED");
        rule!(
            self.conclusion == Conclusion::Unknown || !self.citations.is_empty(),
            "COMMERCIAL_SUPPORT_REQUIRED",
            "citations"
        );
        let unique: HashSet<_> = self.citations.iter().collect();
        rule!(unique.len() == self.citations.len(), "COMMERCIAL_CITATION_DUPLICATE", "citations");
        if let Some(certificate) = &self.certificate {
            rule!(
                self.citations.iter().all(|citation| citation.document().is_some()),
                "CERTIFICATE_DOCUMENT_REQUIRED"
            );
            let dimensions = certificate.dimensions();
            rule!(
                dimensions.iter().all(|(_, d)| d
                    .citation_indexes
                    .iter()
                    .all(|index| *index < self.citations.len())),
                "CERTIFICATE_CITATION_INDEX_INVALID"
            );
            rule!(
                self.conclusion != Conclusion::Supported
                    || (certificate.document_kind == CertificateKind::Supplier
                        && certificate.valid_from.is_some()
                        && certificate.valid_until.is_some()
                        && dimensions.iter().all(|(_, d)| d.coverage == Coverage::Within)),
                "CERTIFICATE_SCOPE_INCOMPLETE"
            );
        }
        Ok(())
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Assessment {
    pub schema_version: String,
    pub assessment_id: Identifier,
    pub kind: AssessmentKind,
    pub candidate_evidence_id: Option<Identifier>,
    pub scope_sha256: Digest,
    pub requirement: Text,
    pub conclusion: Conclusion,
    pub rationale: Str<10, 2000>,
    pub citations: List<Bound, 4>,
    pub certificate: Option<Certificate>,
    pub assessed_by: Identifier,
    pub assessed_at: At,
    pub sha256: Digest,
}

/// How a saved judgement stands today.
#[derive(Debug, Clone, Serialize)]
pub struct Interpretation {
    pub assessment_id: Identifier,
    pub assessment_sha256: Digest,
    pub status: Status,
    pub quotes: Vec<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct AssessmentView {
    pub tenant_id: Identifier,
    pub case_id: Identifier,
    pub revision: i64,
    pub work_sha256: Digest,
    pub checked_at: At,
    pub items: Vec<Interpretation>,
}

/// Digest of what a judgement was about. If it changes, the judgement no longer applies.
pub(crate) fn scope_hash(work: &Revision, candidate: Option<&Identifier>) -> String {
    let evidence = candidate.and_then(|id| work.evidence(id));
    let site = candidate.and_then(|id| {
        let shortlist = work.content.shortlist.as_ref()?;
        shortlist.candidates.iter().find(|c| c.evidence_id == *id).map(|c| &c.operating_site)
    });
    digest(&json!({"scope": work.content.scope, "candidate": evidence, "operating_site": site}))
}

fn refuse(code: &'static str, message: &'static str) -> Error {
    Error::invalid(code, message)
}

impl Cases {
    /// Resolves the quotes of a new judgement and seals it.
    pub(crate) fn assess(
        &self,
        tx: &Tx,
        work: &Revision,
        body: &RecordAssessment,
    ) -> Result<Assessment> {
        let misplaced = || {
            refuse(
                "COMMERCIAL_KIND_SCOPE_INVALID",
                "Esta evaluación no corresponde a este tipo de caso.",
            )
        };
        let supported = body.conclusion == Conclusion::Supported;
        let scope = &work.content.scope;
        if body.kind == AssessmentKind::Fit {
            if work.kind != Kind::Opportunity || body.candidate_evidence_id.is_some() {
                return Err(misplaced());
            }
        } else {
            let id = body.candidate_evidence_id.as_ref().ok_or_else(misplaced)?;
            let candidate = work
                .content
                .shortlist
                .as_ref()
                .and_then(|list| list.candidates.iter().find(|c| c.evidence_id == *id))
                .ok_or_else(misplaced)?;
            let source = work
                .evidence(id)
                .filter(|item| item.kind == EvidenceKind::Directory && work.kind == Kind::Shortlist)
                .ok_or_else(misplaced)?;
            if let (true, Some(certificate)) = (supported, &body.certificate) {
                let name = source.text("name").unwrap_or_default();
                let targets =
                    [name, &scope.activity, &candidate.operating_site, &scope.specification];
                let aligned = certificate
                    .dimensions()
                    .iter()
                    .zip(targets)
                    .all(|((_, d), target)| !target.is_empty() && *d.target == *target);
                if !aligned {
                    return Err(refuse(
                        "CERTIFICATE_TARGET_SCOPE_MISMATCH",
                        "El certificado debe compararse con el proveedor, la actividad, la sede y el producto de este caso.",
                    ));
                }
                if *certificate.holder.observed != *name {
                    return Err(refuse(
                        "CERTIFICATE_HOLDER_MISMATCH",
                        "El titular del certificado no es el proveedor elegido.",
                    ));
                }
                let today = tx.now().date();
                let current = certificate.valid_from.is_some_and(|from| from <= today)
                    && certificate.valid_until.is_some_and(|until| until >= today);
                if !current {
                    return Err(refuse(
                        "CERTIFICATE_NOT_CURRENT",
                        "El certificado no está vigente hoy.",
                    ));
                }
            }
        }
        if supported && scope.specification.is_empty() {
            return Err(refuse(
                "COMMERCIAL_SPECIFICATION_REQUIRED",
                "Escribe primero qué ofreces en el alcance del caso.",
            ));
        }
        let blocked = self.blocked(tx, work)?;
        let resolved = body
            .citations
            .iter()
            .map(|citation| self.resolve(tx, work, citation, &blocked))
            .collect::<Result<Vec<_>>>()?;
        if let (true, Some(certificate)) = (supported, &body.certificate) {
            let quoted = |text: &str| resolved.iter().any(|found| found.quote.contains(text));
            let dimensions = certificate.dimensions().iter().all(|(_, d)| {
                d.citation_indexes.iter().any(|index| resolved[*index].quote.contains(&*d.observed))
            });
            let dates = [certificate.valid_from, certificate.valid_until]
                .iter()
                .all(|date| date.is_some_and(|date| quoted(&date.to_string())));
            if !(dimensions && dates && quoted(&certificate.issuer)) {
                return Err(refuse(
                    "CERTIFICATE_TEXT_SUPPORT_REQUIRED",
                    "Cada dato del certificado debe aparecer en el texto citado.",
                ));
            }
        }
        let bound: Vec<Bound> = resolved.into_iter().map(|found| found.bound).collect();
        crate::seal(&json!({
            "schema_version": "commercial-assessment/1",
            "assessment_id": body.assessment_id,
            "kind": body.kind,
            "candidate_evidence_id": body.candidate_evidence_id,
            "scope_sha256": scope_hash(work, body.candidate_evidence_id.as_ref()),
            "requirement": body.requirement,
            "conclusion": body.conclusion,
            "rationale": body.rationale,
            "citations": bound,
            "certificate": body.certificate,
            "assessed_by": tx.principal_id()?,
            "assessed_at": tx.now(),
        }))
    }

    /// Checks every saved judgement of `work` against the current case and evidence.
    pub fn assessments(&self, tx: &Tx, work: &Revision) -> Result<AssessmentView> {
        let head = self.get(tx, &work.case_id, None)?;
        let blocked = self.blocked(tx, &head)?;
        let today = tx.now().date();
        let mut items = Vec::new();
        for item in &work.content.commercial_assessments {
            let mut quotes = Vec::new();
            let mut status = Status::Current;
            if *item.scope_sha256 == *scope_hash(&head, item.candidate_evidence_id.as_ref()) {
                for bound in &item.citations {
                    match self.resolve(tx, &head, &bound.selection, &blocked) {
                        Ok(found) if found.bound == *bound => quotes.push(found.quote),
                        Ok(_) => status = Status::EvidenceChanged,
                        Err(error) => {
                            status = match Standing::of(error)? {
                                Standing::Changed => Status::EvidenceChanged,
                                Standing::Unavailable => Status::EvidenceUnavailable,
                            }
                        }
                    }
                    if status != Status::Current {
                        quotes.clear();
                        break;
                    }
                }
            } else {
                status = Status::ScopeChanged;
            }
            if status == Status::Current {
                let certificate = item.certificate.as_ref();
                let until = certificate.and_then(|c| c.valid_until);
                let from = certificate.and_then(|c| c.valid_from);
                status = if certificate.is_some_and(|c| c.document_kind == CertificateKind::Issuer)
                {
                    Status::IssuerOnly
                } else if until.is_some_and(|until| until < today) {
                    Status::Expired
                } else if from.is_some_and(|from| from > today) {
                    Status::NotYetValid
                } else {
                    match item.conclusion {
                        Conclusion::Supported => Status::Current,
                        Conclusion::Unknown => Status::Unknown,
                        Conclusion::Contradicted => Status::Contradicted,
                    }
                };
            }
            items.push(Interpretation {
                assessment_id: item.assessment_id.clone(),
                assessment_sha256: item.sha256.clone(),
                status,
                quotes,
            });
        }
        Ok(AssessmentView {
            tenant_id: work.tenant_id.clone(),
            case_id: work.case_id.clone(),
            revision: work.revision,
            work_sha256: work.sha256.clone(),
            checked_at: tx.now(),
            items,
        })
    }

    /// A supported judgement about the offer exists and still holds.
    pub(crate) fn has_cited_fit(&self, tx: &Tx, prior: &Revision, next: &Revision) -> Result<bool> {
        let current: HashSet<Identifier> = self
            .assessments(tx, prior)?
            .items
            .into_iter()
            .filter(|item| item.status == Status::Current)
            .map(|item| item.assessment_id)
            .collect();
        let scope = scope_hash(next, None);
        Ok(next.content.commercial_assessments.iter().any(|item| {
            item.kind == AssessmentKind::Fit
                && item.conclusion == Conclusion::Supported
                && current.contains(&item.assessment_id)
                && *item.scope_sha256 == *scope
        }))
    }
}
