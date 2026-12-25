//! What a company hands in, once and with a signature.
//!
//! It is their word, never an official record. The receipt they get is this same record.

use std::collections::BTreeMap;

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_cases::{digest_of, request_hash};
use traza_db::{Event, Key, Tx};
use traza_kit::{At, Check, Digest, Error, Identifier, Result, Rule, Str, canon, digest, rule};

use crate::{
    answers::{self, Problem},
    chain,
    document::Source,
    inspect::Media,
    ownership::Table,
    portal::{self, Answers, PortalFile},
    receipt::{self, Resource},
    request::{self, Request, Status, event},
    session::{Visit, denied},
    slug::Slug,
};

/// The signature of a person who answers for their company.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Attestation {
    pub signer_name: Str<3, 200>,
    pub signer_role: Str<2, 200>,
    pub accepted: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Submit {
    pub expected_draft_version: i64,
    pub draft_sha256: Digest,
    pub attestation: Attestation,
}

impl Check for Submit {
    fn check(&self) -> Result<(), Rule> {
        rule!(self.attestation.accepted, "KYB_ATTESTATION_REQUIRED", "accepted");
        Ok(())
    }
}

/// A file as it was handed in.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SubmittedFile {
    pub requirement_key: Slug,
    pub document_id: Identifier,
    pub object_sha256: Digest,
    pub media_type: Media,
    pub size_bytes: u64,
}

/// What a company declared, signed and closed. It is their word, never an official record.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Submission {
    pub schema_version: String,
    pub receipt_id: Identifier,
    pub tenant_id: Identifier,
    pub request_id: Identifier,
    pub case_id: Identifier,
    pub request_sha256: Digest,
    pub template_sha256: Digest,
    pub provenance: Source,
    pub values: BTreeMap<Slug, Str<0, 4000>>,
    pub documents: Vec<SubmittedFile>,
    pub ownership: Option<Table>,
    pub ownership_as_of: Option<NaiveDate>,
    pub signer_name: Str<3, 200>,
    pub signer_role: Str<2, 200>,
    pub attestation_sha256: Digest,
    pub draft_sha256: Digest,
    pub submitted_at: At,
    pub sha256: Digest,
}

impl Submission {
    /// What was handed in for a request, if anything was.
    pub(crate) fn of(tx: &Tx, request: &str) -> Result<Option<Self>> {
        let row = tx.one(
            "SELECT payload_json, sha256, receipt_id, case_id FROM kyb_submission
             WHERE tenant_id = ? AND request_id = ?",
            (tx.tenant()?, request),
            |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, String>(2)?,
                    row.get::<_, String>(3)?,
                ))
            },
        )?;
        let Some((payload, sha, receipt, case)) = row else { return Ok(None) };
        let damaged = || {
            Error::integrity(
                "KYB_SUBMISSION_INTEGRITY_INVALID",
                "Las respuestas guardadas no son las mismas que se recibieron.",
            )
        };
        canon::verify_sealed(&payload, "sha256", &sha).map_err(|_| damaged())?;
        let found: Self = serde_json::from_str(&payload).map_err(|_| damaged())?;
        let same = (&*found.receipt_id, &*found.request_id, &*found.case_id);
        if same == (receipt.as_str(), request, case.as_str()) {
            Ok(Some(found))
        } else {
            Err(damaged())
        }
    }
}

/// Hands everything in, once. Repeating the same command gives the same receipt.
pub(crate) fn submit(tx: &Tx, session: &str, body: &Submit, key: &Key) -> Result<Submission> {
    let visit = Visit::enter(tx, session)?;
    let (tx, request) = (&visit.tx, &visit.request);
    let command = request_hash("portal.submit", body);
    if receipt::find(tx, key.as_str(), &command)?.is_some() {
        return Submission::of(tx, &request.request_id)?.ok_or_else(denied);
    }
    visit.open()?;
    let (version, draft) = portal::draft(tx, &request.request_id)?;
    if (version, digest(&draft)) != (body.expected_draft_version, body.draft_sha256.to_string()) {
        return Err(Error::conflict(
            "KYB_DRAFT_VERSION_CONFLICT",
            "Tus respuestas cambiaron desde que abriste esta página. Revísalas antes de enviar.",
        ));
    }
    let mut kept = portal::files(tx, &request.request_id)?;
    kept.retain(|file| file.state != "removed");
    let problems = answers::problems(&request.requirements, &draft, &kept);
    if !problems.is_empty() {
        return Err(incomplete(&problems));
    }
    let submission = sign(tx, request, draft, kept, body)?;
    tx.run(
        "INSERT INTO kyb_submission VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            &*submission.receipt_id,
            tx.tenant()?,
            &*request.request_id,
            &*request.case_id,
            &*submission.sha256,
            traza_kit::canonical(&submission),
            tx.now(),
        ),
    )?;
    let mut next = chain::next(tx, request)?;
    next.status = Status::Submitted;
    next.submitted_at = Some(tx.now());
    next.receipt_id = Some(submission.receipt_id.clone());
    next.submission_sha256 = Some(submission.sha256.clone());
    let saved = request::save(tx, &next)?;
    tx.run(
        "DELETE FROM kyb_submission_draft WHERE tenant_id = ? AND request_id = ?",
        (tx.tenant()?, &*request.request_id),
    )?;
    let left = (Resource::Request, request.request_id.as_str(), saved.revision);
    receipt::keep(tx, key, &command, "portal.submit", left)?;
    tx.audit(submitted(&submission, &saved))?;
    Ok(submission)
}

fn submitted(submission: &Submission, request: &Request) -> Event {
    event("kyb.submitted", "kyb:portal", request)
        .meta("receipt_id", &submission.receipt_id)
        .meta("sha256", &submission.sha256)
        .meta("documents", submission.documents.len())
}

fn sign(
    tx: &Tx,
    request: &Request,
    draft: Answers,
    kept: Vec<PortalFile>,
    body: &Submit,
) -> Result<Submission> {
    let signature = &body.attestation;
    let attestation = json!({
        "text": request.attestation_text, "signer_name": signature.signer_name,
        "signer_role": signature.signer_role, "accepted": true,
    });
    let owners = request.requirements.request_ownership.then_some(draft.ownership);
    let mut values = draft.values;
    values.retain(|_, value| !value.is_empty());
    let mut documents: Vec<_> = kept
        .into_iter()
        .map(|file| SubmittedFile {
            requirement_key: file.requirement_key,
            document_id: file.document_id,
            object_sha256: file.object_sha256,
            media_type: file.media_type,
            size_bytes: file.size_bytes,
        })
        .collect();
    documents.sort_by(|a, b| a.document_id.cmp(&b.document_id));
    let receipt = Submission {
        schema_version: "kyb-submission/1".into(),
        receipt_id: traza_cases::ident(&tx.id("kybreceipt"))?,
        tenant_id: request.tenant_id.clone(),
        request_id: request.request_id.clone(),
        case_id: request.case_id.clone(),
        request_sha256: request.sha256.clone(),
        template_sha256: request.template_sha256.clone(),
        provenance: Source::Declared,
        values,
        documents,
        ownership: owners,
        ownership_as_of: draft.ownership_as_of,
        signer_name: signature.signer_name.clone(),
        signer_role: signature.signer_role.clone(),
        attestation_sha256: digest_of(&attestation)?,
        draft_sha256: body.draft_sha256.clone(),
        submitted_at: tx.now(),
        sha256: body.draft_sha256.clone(),
    };
    traza_cases::seal(&serde_json::to_value(receipt)?)
}

fn incomplete(problems: &[Problem]) -> Error {
    let codes: Vec<_> = problems.iter().take(60).map(ToString::to_string).collect();
    Error::invalid("KYB_SUBMISSION_INCOMPLETE", "Falta completar algo antes de enviar.")
        .with("problems", codes)
}
