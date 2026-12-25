//! The outside company's side of a request.
//!
//! Whoever holds the link reads what that one request asks, keeps a draft, adds files and hands
//! everything in once. Nothing else of the workspace is reachable from here.

use std::collections::BTreeMap;

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_cases::{digest_of, request_hash};
use traza_db::{Actor, Key, Tx};
use traza_kit::{At, Check, Digest, Error, Identifier, Result, Rule, Str, digest, rule, sha256};
use traza_web::App;

use crate::{
    answers, chain,
    document::{self, Document, Origin, Source},
    inspect::Media,
    intake::{self, Bearer, Incoming, Place},
    ownership::{self, Table},
    receipt::{self, Resource},
    request::{self, Status, event},
    session::{Visit, denied},
    slug::Slug,
    submission::Submission,
    template::Requirements,
};

/// Files a company can send for one request, removed ones included.
const MAX_UPLOADS: i64 = 25;

/// What the outside company has written so far.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Answers {
    #[serde(default)]
    pub values: BTreeMap<Slug, Str<0, 4000>>,
    #[serde(default)]
    pub ownership: Table,
    #[serde(default)]
    pub ownership_as_of: Option<NaiveDate>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SaveAnswers {
    pub expected_version: i64,
    pub content: Answers,
}

impl Check for SaveAnswers {
    fn check(&self) -> Result<(), Rule> {
        rule!(self.content.values.len() <= 40, "LIST_TOO_LONG", "values");
        self.content.ownership.check()
    }
}

/// One of their files, as they see it.
#[derive(Debug, Clone, Serialize)]
pub struct PortalFile {
    pub document_id: Identifier,
    pub requirement_key: Slug,
    pub media_type: Media,
    pub size_bytes: u64,
    pub object_sha256: Digest,
    pub display_name: Option<String>,
    /// The state of the file, or `removed`.
    pub state: &'static str,
    pub uploaded_at: At,
}

impl PortalFile {
    /// Whether it takes one of the places of its document.
    pub fn counts(&self) -> bool {
        !matches!(self.state, "removed" | "infected")
    }
}

/// Everything the holder of a link may see.
#[derive(Debug, Clone, Serialize)]
pub struct PortalView {
    pub request_id: Identifier,
    pub recipient_name: Str<2, 200>,
    pub recipient_organization: Str<2, 200>,
    pub template_name: Str<3, 200>,
    pub purpose: Str<10, 1000>,
    pub purpose_notice: Str<20, 4000>,
    pub retention_notice: Str<20, 2000>,
    pub attestation_text: Str<20, 2000>,
    pub requirements: Requirements,
    pub status: &'static str,
    pub expires_at: At,
    pub session_expires_at: At,
    pub draft_version: i64,
    pub draft_sha256: Digest,
    pub draft: Answers,
    pub documents: Vec<PortalFile>,
    pub receipt: Option<Submission>,
    pub scanner_configured: bool,
}

pub(crate) fn not_requested() -> Error {
    Error::invalid("KYB_DOCUMENT_NOT_REQUESTED", "Ese documento no hace parte del formulario.")
}

fn view(visit: &Visit<'_>, antivirus: bool) -> Result<PortalView> {
    let (tx, request) = (&visit.tx, &visit.request);
    let (draft_version, draft) = draft(tx, &request.request_id)?;
    Ok(PortalView {
        request_id: request.request_id.clone(),
        recipient_name: request.recipient.name.clone(),
        recipient_organization: request.recipient.organization.clone(),
        template_name: request.template_name.clone(),
        purpose: request.purpose.clone(),
        purpose_notice: request.purpose_notice.clone(),
        retention_notice: request.retention_notice.clone(),
        attestation_text: request.attestation_text.clone(),
        requirements: request.requirements.clone(),
        status: if request.status == Status::Submitted { "submitted" } else { "open" },
        expires_at: request.expires_at,
        session_expires_at: visit.until,
        draft_version,
        draft_sha256: digest_of(&draft)?,
        draft,
        documents: files(tx, &request.request_id)?,
        receipt: Submission::of(tx, &request.request_id)?,
        scanner_configured: antivirus,
    })
}

pub(crate) fn draft(tx: &Tx, request: &str) -> Result<(i64, Answers)> {
    let row = tx.one(
        "SELECT version, sha256, payload_json FROM kyb_submission_draft
         WHERE tenant_id = ? AND request_id = ?",
        (tx.tenant()?, request),
        |row| Ok((row.get::<_, i64>(0)?, row.get::<_, String>(1)?, row.get::<_, String>(2)?)),
    )?;
    let Some((version, sha, payload)) = row else { return Ok((0, Answers::default())) };
    let answers: Answers = serde_json::from_str(&payload)?;
    if digest(&answers) == sha {
        return Ok((version, answers));
    }
    Err(Error::integrity("KYB_DRAFT_INTEGRITY", "El borrador guardado no se pudo leer."))
}

pub(crate) fn files(tx: &Tx, request: &str) -> Result<Vec<PortalFile>> {
    let ids: Vec<String> = tx.values(
        "SELECT document_id FROM document_state WHERE tenant_id = ? AND request_id = ?
         ORDER BY document_id LIMIT 100",
        (tx.tenant()?, request),
    )?;
    let mut files = Vec::new();
    for id in ids {
        let view = document::view(tx, chain::load(tx, &id, None)?)?;
        let removed = view.document.quarantine.removed();
        let document = view.document;
        files.push(PortalFile {
            document_id: document.document_id,
            requirement_key: document.requirement_key.ok_or_else(denied)?,
            media_type: document.media_type,
            size_bytes: document.object.size_bytes,
            object_sha256: document.object.sha256,
            display_name: view.display_name,
            state: if removed { "removed" } else { document.quarantine.as_str() },
            uploaded_at: document.uploaded_at,
        });
    }
    files.sort_by_key(|file| file.uploaded_at);
    Ok(files)
}

/// Everything the holder of an open session may see.
pub(crate) fn look(tx: &Tx, session: &str, antivirus: bool) -> Result<PortalView> {
    view(&Visit::enter(tx, session)?, antivirus)
}

/// The same, and the name of the person who asked. It is all an outsider learns of the workspace.
pub(crate) fn invitation(tx: &Tx, session: &str, antivirus: bool) -> Result<(PortalView, String)> {
    let visit = Visit::enter(tx, session)?;
    let sender = visit.tx.name_of(&visit.request.issued_by)?;
    Ok((view(&visit, antivirus)?, sender))
}

/// Keeps what has been written so far. The page does it by itself while the person writes.
pub(crate) fn save(tx: &Tx, session: &str, body: &SaveAnswers, key: &Key) -> Result<i64> {
    let visit = Visit::enter(tx, session)?;
    let (tx, request) = (&visit.tx, &visit.request);
    let command = request_hash("portal.draft", body);
    if let Some(done) = receipt::find(tx, key.as_str(), &command)? {
        return Ok(done.revision);
    }
    visit.open()?;
    let (version, _) = draft(tx, &request.request_id)?;
    if version != body.expected_version {
        return Err(Error::conflict(
            "KYB_DRAFT_VERSION_CONFLICT",
            "Este formulario cambió en otra ventana. Recarga la página para ver lo último.",
        )
        .with("current", version));
    }
    answers::admit(&request.requirements, &body.content)?;
    body.content.ownership.summary().map_err(ownership::inconsistent)?;
    let next = version + 1;
    let payload = traza_kit::canonical(&body.content);
    tx.run(
        "INSERT INTO kyb_submission_draft VALUES (?1, ?2, ?3, ?4, ?5, ?6)
         ON CONFLICT(tenant_id, request_id) DO UPDATE SET version = excluded.version,
            sha256 = excluded.sha256, payload_json = excluded.payload_json,
            updated_at = excluded.updated_at",
        (tx.tenant()?, &*request.request_id, next, sha256(payload.as_bytes()), payload, tx.now()),
    )?;
    let left = (Resource::Request, request.request_id.as_str(), next);
    receipt::keep(tx, key, &command, "portal.draft", left)?;
    Ok(next)
}

/// The outside company, adding a file through its link.
pub(crate) struct Guest<'a> {
    pub app: &'a App,
    pub who: Actor,
    pub session: &'a str,
    /// Which of the documents asked for this file is.
    pub slot: Slug,
}

impl Bearer for Guest<'_> {
    fn within<T>(&self, work: impl FnOnce(&Tx, Place) -> Result<T>) -> Result<T> {
        self.app.db.write(&self.who, |tx| {
            let visit = Visit::enter(tx, self.session)?;
            visit.open()?;
            let request = &visit.request;
            let place = Place {
                case_id: request.case_id.clone(),
                origin: Origin::Counterparty,
                provenance: Source::Declared,
                request: Some((request.request_id.clone(), self.slot.clone())),
            };
            work(&visit.tx, place)
        })
    }

    fn admit(&self, tx: &Tx, place: &Place, file: &Incoming) -> Result<()> {
        let (id, slot) = place.request.as_ref().ok_or_else(denied)?;
        let request = request::load(tx, id, None)?;
        let asked = &request.requirements.documents;
        let wanted = asked.iter().find(|item| item.document_key == *slot);
        let wanted = wanted.ok_or_else(not_requested)?;
        if !wanted.accepted_media_types.contains(&file.media) {
            let kinds = Media::names(&wanted.accepted_media_types);
            return Err(Error::invalid(
                "KYB_MEDIA_TYPE_NOT_ACCEPTED",
                format!("Aquí solo se recibe {kinds}, y este archivo es {}.", file.media.label()),
            ));
        }
        let kept = files(tx, id)?;
        let kept = kept.iter().filter(|file| file.requirement_key == *slot && file.counts());
        if kept.count() >= wanted.max_files {
            return Err(Error::conflict(
                "KYB_DOCUMENT_SLOT_FULL",
                "Quita un archivo antes de agregar otro en este lugar.",
            ));
        }
        tx.run_one(
            "UPDATE kyb_request_state SET uploads = uploads + 1
             WHERE tenant_id = ? AND request_id = ? AND uploads < ?",
            (tx.tenant()?, &**id, MAX_UPLOADS),
            || {
                Error::too_large(
                    "KYB_UPLOAD_LIMIT",
                    "Ya se enviaron 25 archivos con este enlace, que es el máximo. Pide uno nuevo.",
                )
            },
        )
    }
}

/// Takes back a file before handing everything in.
pub(crate) fn remove(tx: &Tx, session: &str, id: &str, key: &Key) -> Result<Document> {
    let visit = Visit::enter(tx, session)?;
    visit.open()?;
    let (tx, request) = (&visit.tx, &visit.request);
    let command = request_hash(&format!("portal.remove:{id}"), &json!({}));
    if let Some(done) = receipt::find(tx, key.as_str(), &command)? {
        return chain::load(tx, id, Some(done.revision));
    }
    let prior: Document = chain::load(tx, id, None)?;
    if prior.request_id.as_ref() != Some(&request.request_id) {
        return Err(<Document as chain::Chained>::missing());
    }
    let why = "Retirado por la contraparte antes del envío.";
    let saved = intake::withdraw(tx, &prior, Str::clip(why), None)?;
    let left = (Resource::Document, id, saved.revision);
    receipt::keep(tx, key, &command, "portal.remove", left)?;
    tx.audit(event("kyb.upload_removed", "kyb:portal", request).meta("document_id", id))?;
    Ok(saved)
}
