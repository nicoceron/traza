//! The outside company's side of a request.
//!
//! Whoever holds the link reads what that one request asks, keeps a draft, adds files and hands
//! everything in once. Nothing else of the workspace is reachable from here. A link that is
//! wrong, expired, cancelled or already used always gets the same answer, so nobody learns
//! anything by trying.

use std::collections::BTreeMap;

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_cases::{digest_of, folder, request_hash};
use traza_db::{Actor, Event, Key, Pepper, Tx};
use traza_kit::{
    At, Check, Digest, Error, Identifier, Result, Rule, Str, canon, digest, rule, sha256,
};
use traza_web::App;

use crate::{
    answers::{self, Problem},
    chain,
    document::{self, Document, Origin, Source},
    inspect::Media,
    intake::{self, Bearer, Incoming, Place},
    ownership::{self, Table},
    receipt::{self, Resource},
    request::{self, Request, Status, event},
    slug::Slug,
    template::Requirements,
};

/// Minutes a session lasts without being used.
const SESSION_MINUTES: i64 = 60;
const MAX_SESSIONS: i64 = 5;
const MAX_OPENS: i64 = 50;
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

/// Every reason to refuse a link, as one answer.
pub(crate) fn denied() -> Error {
    Error::unauthorized(
        "KYB_LINK_UNAVAILABLE",
        "Este enlace no abre. Puede estar incompleto, haber vencido, haberse anulado o haberse usado ya para responder.",
    )
}

/// The session of this browser is over. Opening the link again gives another one.
pub(crate) fn ended() -> Error {
    Error::unauthorized(
        "KYB_LINK_UNAVAILABLE",
        "Tu sesión terminó. Abre otra vez el enlace que te enviaron. Mientras siga vigente, encontrarás lo que habías guardado.",
    )
    .with("session", "ended")
}

pub(crate) fn not_requested() -> Error {
    Error::invalid("KYB_DOCUMENT_NOT_REQUESTED", "Ese documento no hace parte del formulario.")
}

fn actor(request: &str) -> String {
    format!("kyb-request:{request}")
}

/// Someone from outside with an open session. Its transaction has no permission: everything it
/// may do is written here.
pub(crate) struct Visit<'c> {
    pub tx: Tx<'c>,
    pub request: Request,
    pub until: At,
}

impl<'c> Visit<'c> {
    /// Checks the session and everything it depends on, again in every transaction.
    pub fn enter(tx: &Tx<'c>, session: &str) -> Result<Self> {
        let row = tx.one(
            "SELECT r.tenant_id, r.request_id, r.revision, r.status, s.expires_at
             FROM kyb_portal_session s JOIN kyb_request_state r
                ON r.tenant_id = s.tenant_id AND r.request_id = s.request_id
             WHERE s.token_hash = ? AND s.closed_at IS NULL
               AND cpdi_utc_deadline(s.expires_at) > cpdi_utc_deadline(?)",
            (sha256(session.as_bytes()), tx.now()),
            |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?, row.get(4)?)),
        )?;
        let (tenant, id, revision, status, until) = row.ok_or_else(ended)?;
        Self::check(tx, tenant, id, (revision, status), until)
    }

    fn check(
        tx: &Tx<'c>,
        tenant: String,
        id: String,
        state: (i64, Status),
        until: At,
    ) -> Result<Self> {
        let guest = tx.as_guest(&tenant, &actor(&id));
        let request = usable(&guest, &id, state).map_err(|error| {
            // A fault of Traza is not a bad link, and must not look like one.
            if error.status() >= 500 { error } else { denied() }
        })?;
        match request.standing(tx.now()) {
            Status::Revoked | Status::Expired => Err(denied()),
            _ => Ok(Self { tx: guest, request, until }),
        }
    }

    /// Fails once everything was handed in.
    pub fn open(&self) -> Result<()> {
        if self.request.status != Status::Submitted {
            return Ok(());
        }
        Err(Error::conflict("KYB_ALREADY_SUBMITTED", "Ya enviaste tus respuestas."))
    }

    pub fn view(&self, antivirus: bool) -> Result<PortalView> {
        let (tx, request) = (&self.tx, &self.request);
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
            session_expires_at: self.until,
            draft_version,
            draft_sha256: digest_of(&draft)?,
            draft,
            documents: files(tx, &request.request_id)?,
            receipt: Submission::of(tx, &request.request_id)?,
            scanner_configured: antivirus,
        })
    }
}

/// The request behind a link, while its case is open and whoever sent it may still ask.
fn usable(tx: &Tx, id: &str, state: (i64, Status)) -> Result<Request> {
    let request = request::load(tx, id, None)?;
    folder::visible(tx, &request.case_id)?;
    let (sender, _) = tx.member(&request.issued_by)?;
    if (request.revision, request.status) == state && sender.can("kyb:request") {
        Ok(request)
    } else {
        Err(denied())
    }
}

fn draft(tx: &Tx, request: &str) -> Result<(i64, Answers)> {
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

fn files(tx: &Tx, request: &str) -> Result<Vec<PortalFile>> {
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

fn plausible(token: &str) -> Result<()> {
    if (40..=128).contains(&token.len()) { Ok(()) } else { Err(denied()) }
}

/// The visit a link opens, before anything is written.
fn knock<'c>(tx: &Tx<'c>, token: &str) -> Result<Visit<'c>> {
    let row = tx.one(
        "SELECT tenant_id, request_id, revision, status FROM kyb_request_state
         WHERE token_hash = ?",
        [sha256(token.as_bytes())],
        |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?)),
    )?;
    let (tenant, id, revision, status) = row.ok_or_else(denied)?;
    let visit = Visit::check(tx, tenant, id, (revision, status), tx.now())?;
    // After the submission only the sessions that were already open can see the receipt.
    if visit.request.status == Status::Submitted { Err(denied()) } else { Ok(visit) }
}

/// A new session and until when it lasts. The browser keeps it in a cookie of its own.
pub(crate) struct Session {
    pub token: String,
    pub until: At,
}

/// Trades a link for a session. `previous` is the session this browser already had, which the
/// new one replaces, so opening the same link many times never locks anyone out.
pub(crate) fn exchange(
    app: &App,
    who: &Actor,
    token: &str,
    previous: Option<&str>,
) -> Result<Session> {
    plausible(token)?;
    // Wrong links are refused without waiting for the only writer of the database.
    app.db.read(who, |tx| knock(tx, token).map(drop))?;
    app.db.write(who, |tx| {
        let Visit { tx, request: prior, .. } = knock(tx, token)?;
        let of = (tx.tenant()?, prior.request_id.as_str());
        tx.run(
            "DELETE FROM kyb_portal_session WHERE tenant_id = ?1 AND request_id = ?2
               AND (closed_at IS NOT NULL OR token_hash = ?3
                OR cpdi_utc_deadline(expires_at) <= cpdi_utc_deadline(?4))",
            (of.0, of.1, previous.map(|token| sha256(token.as_bytes())), tx.now()),
        )?;
        let live = tx.count(
            "SELECT count(*) FROM kyb_portal_session WHERE tenant_id = ? AND request_id = ?",
            of,
        )?;
        if live >= MAX_SESSIONS || prior.open_count >= MAX_OPENS {
            return Err(Error::too_large(
                "KYB_SESSION_LIMIT",
                "Este enlace está abierto en demasiados lugares. Cierra los otros o vuelve a intentarlo en una hora.",
            ));
        }
        let mut next = chain::next(&tx, &prior)?;
        next.status = Status::Opened;
        next.first_opened_at = prior.first_opened_at.or(Some(tx.now()));
        next.last_opened_at = Some(tx.now());
        next.open_count += 1;
        let saved = request::save(&tx, &next)?;
        let session = Session { token: Pepper::token(), until: lasting(&tx, &saved) };
        tx.run(
            "INSERT INTO kyb_portal_session VALUES (?, ?, ?, ?, NULL)",
            (sha256(session.token.as_bytes()), of.0, of.1, session.until),
        )?;
        tx.audit(
            event("kyb.request_opened", "kyb:portal", &saved)
                .meta("open_count", saved.open_count)
                .meta("recipient_identity", "capability_holder_not_identified"),
        )?;
        Ok(session)
    })
}

fn lasting(tx: &Tx, request: &Request) -> At {
    request.expires_at.min(tx.now() + chrono::TimeDelta::minutes(SESSION_MINUTES))
}

/// Everything the holder of an open session may see.
pub(crate) fn look(tx: &Tx, session: &str, antivirus: bool) -> Result<PortalView> {
    Visit::enter(tx, session)?.view(antivirus)
}

/// The same, and the name of the person who asked. It is all an outsider learns of the workspace.
pub(crate) fn invitation(tx: &Tx, session: &str, antivirus: bool) -> Result<(PortalView, String)> {
    let visit = Visit::enter(tx, session)?;
    let sender = visit.tx.name_of(&visit.request.issued_by)?;
    Ok((visit.view(antivirus)?, sender))
}

/// Gives more time to a session that is being used. `None` while it still has plenty.
pub(crate) fn renew(app: &App, who: &Actor, session: &str) -> Result<Option<At>> {
    let ending = |visit: &Visit<'_>| {
        let left = *visit.until - *visit.tx.now();
        let more = lasting(&visit.tx, &visit.request) > visit.until;
        more && left < chrono::TimeDelta::minutes(SESSION_MINUTES / 2)
    };
    if !app.db.read(who, |tx| Ok(ending(&Visit::enter(tx, session)?)))? {
        return Ok(None);
    }
    app.db.write(who, |tx| {
        let visit = Visit::enter(tx, session)?;
        let until = lasting(&visit.tx, &visit.request);
        tx.run(
            "UPDATE kyb_portal_session SET expires_at = ? WHERE token_hash = ?",
            (until, sha256(session.as_bytes())),
        )?;
        Ok(Some(until))
    })
}

/// Ends a session. It always works, also for one that no longer existed.
pub(crate) fn close(tx: &Tx, session: &str) -> Result<()> {
    tx.run(
        "UPDATE kyb_portal_session SET closed_at = ? WHERE token_hash = ? AND closed_at IS NULL",
        (tx.now(), sha256(session.as_bytes())),
    )?;
    Ok(())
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

/// Hands everything in, once. Repeating the same command gives the same receipt.
pub(crate) fn submit(tx: &Tx, session: &str, body: &Submit, key: &Key) -> Result<Submission> {
    let visit = Visit::enter(tx, session)?;
    let (tx, request) = (&visit.tx, &visit.request);
    let command = request_hash("portal.submit", body);
    if receipt::find(tx, key.as_str(), &command)?.is_some() {
        return Submission::of(tx, &request.request_id)?.ok_or_else(denied);
    }
    visit.open()?;
    let (version, draft) = draft(tx, &request.request_id)?;
    if (version, digest(&draft)) != (body.expected_draft_version, body.draft_sha256.to_string()) {
        return Err(Error::conflict(
            "KYB_DRAFT_VERSION_CONFLICT",
            "Tus respuestas cambiaron desde que abriste esta página. Revísalas antes de enviar.",
        ));
    }
    let mut kept = files(tx, &request.request_id)?;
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
