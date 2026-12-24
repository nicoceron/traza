//! Exact quotes that support a judgement.

use serde::{Deserialize, Serialize};
use traza_kit::{Check, Digest, Error, Identifier, Kind, Result, Rule, choice, digest, rule};

use crate::{
    buyer::OpportunityEvidence,
    work::{EvidenceKind, Provenance, Revision},
};

choice! {
    pub enum ExtractionReview {
        Unreviewed = "unreviewed" => "Sin revisar",
        Accepted = "accepted" => "Aceptada",
        Rejected = "rejected" => "Rechazada",
        NeedsInformation = "needs_information" => "Falta información",
    }
}

choice! {
    pub enum LocatorMethod {
        Span = "text_layer_span" => "Texto del documento",
        Manual = "manual_transcription" => "Transcripción a mano",
    }
}

/// What a judgement rests on.
#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(tag = "kind")]
pub enum Citation {
    #[serde(rename = "source_text")]
    Source(SourceText),
    #[serde(rename = "document_extraction")]
    Document(DocumentText),
}

/// A span of the description of a public record.
#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SourceText {
    pub evidence_id: Identifier,
    pub evidence_sha256: Digest,
    pub observation_id: Identifier,
    #[serde(default = "description")]
    pub field: String,
    pub start: usize,
    pub end: usize,
    pub quote_sha256: Digest,
}

fn description() -> String {
    "description".into()
}

/// A value read from an uploaded document.
#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DocumentText {
    pub extraction_id: Identifier,
    pub extraction_revision: i64,
    pub extraction_sha256: Digest,
    pub document_id: Identifier,
    pub document_revision: i64,
    pub document_sha256: Digest,
}

impl Citation {
    pub fn document(&self) -> Option<&DocumentText> {
        match self {
            Self::Document(document) => Some(document),
            Self::Source(_) => None,
        }
    }
}

impl Check for Citation {
    fn check(&self) -> Result<(), Rule> {
        if let Self::Source(text) = self {
            rule!(text.field == "description", "COMMERCIAL_CITATION_FIELD_INVALID", "field");
            rule!(
                text.end > text.start && text.end - text.start <= 2000,
                "COMMERCIAL_CITATION_SPAN_INVALID",
                "end"
            );
        }
        Ok(())
    }
}

/// Where in a document a value was read.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Locator {
    pub document_id: Identifier,
    pub object_sha256: Digest,
    pub page_number: u32,
    pub method: LocatorMethod,
    #[serde(default)]
    pub start: Option<usize>,
    #[serde(default)]
    pub end: Option<usize>,
    #[serde(default)]
    pub page_text_sha256: Option<Digest>,
    pub quote_sha256: Digest,
}

impl Check for Locator {
    fn check(&self) -> Result<(), Rule> {
        let spanned = self.method == LocatorMethod::Span;
        let marks = [self.start.is_some(), self.end.is_some(), self.page_text_sha256.is_some()];
        rule!(marks.iter().all(|mark| *mark == spanned), "LOCATOR_SPAN_INCONSISTENT");
        if let (Some(start), Some(end)) = (self.start, self.end) {
            rule!(end > start && end - start <= 2000, "LOCATOR_SPAN_INVALID");
        }
        Ok(())
    }
}

/// A citation tied to the exact version of what it quotes.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Bound {
    pub selection: Citation,
    pub provenance: Provenance,
    /// `original_observation`, `extracted_value` or `analyst_transcription`.
    pub processing: String,
    pub source_identity: String,
    pub source_revision: String,
    pub artifact_sha256: Digest,
    #[serde(default)]
    pub locator: Option<Locator>,
    #[serde(default)]
    pub extraction_review: Option<ExtractionReview>,
    pub quote_sha256: Digest,
}

/// A citation that was found, with its quote and the value read from it.
#[derive(Debug, Clone)]
pub struct Resolved {
    pub bound: Bound,
    pub quote: String,
    pub value: String,
}

/// Finds a quoted span in the public records kept by the case.
pub(crate) fn source_text(work: &Revision, text: &SourceText) -> Result<Resolved> {
    let evidence = work
        .evidence(&text.evidence_id)
        .filter(|item| {
            item.kind == EvidenceKind::Procurement && item.sha256 == text.evidence_sha256
        })
        .ok_or_else(invalid)?;
    let packet = OpportunityEvidence::read(evidence)?;
    let chosen = packet.intent.observation_ids.iter().any(|id| *id == *text.observation_id);
    let row = packet
        .snapshot
        .row(&text.observation_id)
        .filter(|_| chosen && packet.tenant_id == *work.tenant_id)
        .ok_or_else(invalid)?;
    let quote: String =
        row.description.chars().skip(text.start).take(text.end - text.start).collect();
    if quote.chars().count() != text.end - text.start || digest(&quote) != *text.quote_sha256 {
        return Err(invalid());
    }
    Ok(Resolved {
        bound: Bound {
            selection: Citation::Source(text.clone()),
            provenance: Provenance::Official,
            processing: "original_observation".into(),
            source_identity: evidence.source_identity.to_string(),
            source_revision: evidence.source_revision.to_string(),
            artifact_sha256: evidence.sha256.clone(),
            locator: None,
            extraction_review: None,
            quote_sha256: text.quote_sha256.clone(),
        },
        value: quote.clone(),
        quote,
    })
}

pub fn invalid() -> Error {
    Error::invalid(
        "COMMERCIAL_CITATION_INVALID",
        "Abre de nuevo la evidencia exacta antes de citarla.",
    )
}

/// How a citation stands today, for judgements that were saved earlier.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Standing {
    Changed,
    Unavailable,
}

impl Standing {
    /// Reads a failure to resolve as the state of the evidence. Real faults stay faults.
    pub fn of(error: Error) -> Result<Self> {
        match error.kind() {
            Kind::Internal | Kind::Integrity => Err(error),
            Kind::NotFound | Kind::Unavailable => Ok(Self::Unavailable),
            Kind::Conflict if !error.code().ends_with("CHANGED") => Ok(Self::Unavailable),
            _ => Ok(Self::Changed),
        }
    }
}
