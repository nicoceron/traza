//! A form sent to one outside company, which answers through a link that only it receives.
//!
//! Traza sends no emails. Whoever creates the request sees the link once and hands it over
//! through a channel they trust. A lost link is never shown again: the request is cancelled and
//! another one takes its place.

use serde::{Deserialize, Deserializer, Serialize};
use traza_cases::{Cases, Draft, folder, request_hash, same_version, work::Task};
use traza_db::{Actor, Event, Key, Pepper, Tx};
use traza_kit::{
    At, Check, Digest, Error, Identifier, Page, Result, Rule, Str, choice, rule, sha256,
};
use traza_web::{App, Shared};

use crate::{
    chain::{self, Chained, stamp, unsealed},
    document::Reason,
    intake,
    receipt::{self, Resource},
    slug::Slug,
    submission::Submission,
    template::{self, Context, Requirements},
};

/// An address that a person can write to. Traza only shows it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(transparent)]
pub struct Email(String);

impl Email {
    pub fn new(text: &str) -> Result<Self, &'static str> {
        let text = text.trim();
        let odd = |c: char| c.is_whitespace() || matches!(c, '<' | '>' | '@');
        let valid = text.rsplit_once('.').is_some_and(|(start, ending)| {
            let length = ending.chars().count();
            let (name, host) = start.split_once('@').unwrap_or_default();
            (2..=63).contains(&length)
                && !name.is_empty()
                && !host.is_empty()
                && name.chars().count() <= 64
                && ![name, host, ending].iter().any(|part| part.contains(odd))
        });
        if valid && text.chars().count() <= 254 {
            Ok(Self(text.into()))
        } else {
            Err("KYB_EMAIL_INVALID")
        }
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }
}

impl<'de> Deserialize<'de> for Email {
    fn deserialize<D: Deserializer<'de>>(source: D) -> Result<Self, D::Error> {
        Self::new(&String::deserialize(source)?).map_err(serde::de::Error::custom)
    }
}

/// The person of the other company who should receive the link.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Recipient {
    pub name: Str<2, 200>,
    pub organization: Str<2, 200>,
    #[serde(default)]
    pub email: Option<Email>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CreateRequest {
    pub case_id: Identifier,
    pub expected_case_revision: i64,
    pub template_id: Identifier,
    pub template_revision: i64,
    pub template_sha256: Digest,
    pub recipient: Recipient,
    pub purpose: Str<10, 1000>,
    pub expires_in_days: i64,
}

impl Check for CreateRequest {
    fn check(&self) -> Result<(), Rule> {
        let days = (1..=30).contains(&self.expires_in_days);
        rule!(days, "TEMPLATE_VALIDITY_INVALID", "expires_in_days");
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Revoke {
    pub expected_revision: i64,
    pub reason: Reason,
}
traza_kit::unchecked!(Revoke);

choice! {
    /// Where a request stands. `Expired` is never stored: the date decides it.
    pub enum Status {
        Issued = "issued" => "Sin abrir",
        Opened = "opened" => "En curso",
        Submitted = "submitted" => "Respondida",
        Revoked = "revoked" => "Anulada",
        Expired = "expired" => "Vencida",
    }
}

/// One version of a request. It keeps a copy of everything the other company was told.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub request_id: Identifier,
    pub revision: i64,
    pub case_id: Identifier,
    pub case_revision: i64,
    pub task_id: Identifier,
    pub template_id: Identifier,
    pub template_revision: i64,
    pub template_sha256: Digest,
    pub template_name: Str<3, 200>,
    pub purpose_notice: Str<20, 4000>,
    pub retention_notice: Str<20, 2000>,
    pub attestation_text: Str<20, 2000>,
    pub context: Context,
    pub requirements: Requirements,
    pub recipient: Recipient,
    pub purpose: Str<10, 1000>,
    pub delivery: String,
    pub email_delivery: String,
    pub status: Status,
    pub expires_at: At,
    pub issued_by: Identifier,
    pub issued_at: At,
    #[serde(default)]
    pub first_opened_at: Option<At>,
    #[serde(default)]
    pub last_opened_at: Option<At>,
    #[serde(default)]
    pub open_count: i64,
    #[serde(default)]
    pub submitted_at: Option<At>,
    #[serde(default)]
    pub receipt_id: Option<Identifier>,
    #[serde(default)]
    pub submission_sha256: Option<Digest>,
    #[serde(default)]
    pub revoked_by: Option<Identifier>,
    #[serde(default)]
    pub revoked_at: Option<At>,
    #[serde(default)]
    pub revocation_reason: Str<0, 2000>,
    pub updated_by: String,
    pub updated_at: At,
    pub previous_sha256: Option<Digest>,
    pub sha256: Digest,
}

impl Chained for Request {
    const TABLE: &'static str = "kyb_request_revision";
    const ID: &'static str = "request_id";
    const COLUMNS: &'static [(&'static str, &'static str)] = &[
        ("tenant_id", "$.tenant_id"),
        ("request_id", "$.request_id"),
        ("revision", "$.revision"),
        ("case_id", "$.case_id"),
        ("status", "$.status"),
        ("actor_id", "$.updated_by"),
        ("sha256", "$.sha256"),
    ];
    const LIMIT: usize = 131_072;

    fn missing() -> Error {
        Error::missing("KYB_REQUEST_NOT_FOUND", "Esa solicitud no existe o no tienes acceso.")
    }
    fn damaged() -> Error {
        Error::integrity(
            "KYB_REQUEST_INTEGRITY_INVALID",
            "El historial guardado de esta solicitud no es válido.",
        )
    }
    fn too_large() -> Error {
        Error::invalid(
            "KYB_REQUEST_TOO_LARGE",
            "La solicitud es demasiado larga. Acorta el formulario.",
        )
    }
    stamp!();
}

impl RequestView {
    /// Whether the other company can still answer.
    pub fn open(&self) -> bool {
        matches!(self.effective_status, Status::Issued | Status::Opened)
    }
}

impl Request {
    pub fn standing(&self, now: At) -> Status {
        let open = matches!(self.status, Status::Issued | Status::Opened);
        if open && self.expires_at <= now { Status::Expired } else { self.status }
    }

    /// Whether the form has a question with this name.
    pub fn asks_for(&self, field: &Slug) -> bool {
        self.requirements.fields.iter().any(|asked| asked.field_id == *field)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RequestView {
    pub request: Request,
    pub effective_status: Status,
}

/// A new request and its link, which nobody can read again.
#[derive(Clone, Serialize)]
pub struct Issued {
    pub request: Request,
    pub link: String,
    pub case_revision: i64,
}

fn view(tx: &Tx, request: Request) -> RequestView {
    let effective_status = request.standing(tx.now());
    RequestView { request, effective_status }
}

pub(crate) fn load(tx: &Tx, id: &str, revision: Option<i64>) -> Result<Request> {
    chain::load(tx, id, revision)
}

pub fn get(tx: &Tx, id: &str, revision: Option<i64>) -> Result<RequestView> {
    tx.require("case:read")?;
    let request = load(tx, id, revision)?;
    folder::visible(tx, &request.case_id)?;
    Ok(view(tx, request))
}

pub fn list(tx: &Tx, case: &str, after: &str, limit: usize) -> Result<Page<RequestView>> {
    tx.require("case:read")?;
    folder::visible(tx, case)?;
    let mut ids: Vec<String> = tx.values(
        "SELECT request_id FROM kyb_request_state
         WHERE tenant_id = ? AND case_id = ? AND request_id > ? ORDER BY request_id LIMIT ?",
        (tx.tenant()?, case, after, limit as i64 + 1),
    )?;
    let more = ids.len() > limit;
    ids.truncate(limit);
    let next_cursor = ids.last().filter(|_| more).cloned();
    let items = ids.iter().map(|id| Ok(view(tx, load(tx, id, None)?)));
    Ok(Page { items: items.collect::<Result<_>>()?, next_cursor })
}

/// Every request of a case, newest first.
pub(crate) fn of_case(tx: &Tx, case: &str) -> Result<Vec<RequestView>> {
    let mut found = list(tx, case, "", 500)?.items;
    found.sort_by_key(|view| std::cmp::Reverse(view.request.issued_at));
    Ok(found)
}

/// What the other company handed in, once it did.
pub fn submission(tx: &Tx, id: &str) -> Result<Submission> {
    get(tx, id, None)?;
    Submission::of(tx, id)?.ok_or_else(|| {
        Error::missing(
            "KYB_SUBMISSION_NOT_FOUND",
            "La otra empresa todavía no ha enviado sus respuestas.",
        )
    })
}

/// Saves a version and keeps the table that finds requests by link in step with it.
pub(crate) fn save(tx: &Tx, value: &Request) -> Result<Request> {
    let saved = chain::save(tx, value)?;
    if saved.revision > 1 {
        tx.run(
            "UPDATE kyb_request_state SET revision = ?, status = ?, receipt_id = ?
             WHERE tenant_id = ? AND request_id = ?",
            (
                saved.revision,
                saved.status,
                saved.receipt_id.as_deref(),
                tx.tenant()?,
                &*saved.request_id,
            ),
        )?;
    }
    Ok(saved)
}

pub(crate) fn event(kind: &str, verb: &str, request: &Request) -> Event {
    Event::new(kind, verb, "case", &request.case_id)
        .reason("kyb_request")
        .meta("request_id", &request.request_id)
}

/// Asks an outside company to fill in a form, and adds the wait for it to the case as a task.
pub fn create(tx: &Tx, app: &App, body: &CreateRequest, key: &Key) -> Result<Issued> {
    tx.require("kyb:request")?;
    tx.require("case:write")?;
    let command = request_hash("kyb.request.create", body);
    if receipt::find(tx, key.as_str(), &command)?.is_some() {
        return Err(Error::conflict(
            "KYB_LINK_ALREADY_ISSUED",
            "El enlace se mostró una sola vez. Si se perdió, anula la solicitud y crea otra.",
        ));
    }
    let form = template::get(tx, &body.template_id, Some(body.template_revision), true)?;
    if form.sha256 != body.template_sha256 {
        return Err(Error::conflict(
            "KYB_TEMPLATE_SELECTION_MISMATCH",
            "El formulario cambió mientras lo elegías. Elígelo de nuevo.",
        ));
    }
    template::usable(tx, &form.content)?;
    let cases = app.get::<Cases>();
    let work = cases.get(tx, &body.case_id, None)?;
    same_version(work.revision, body.expected_case_revision)?;
    let context = facts(&work);
    let requirements = form.content.applied_to(&context);
    if requirements.is_empty() {
        return Err(Error::invalid(
            "KYB_REQUEST_EMPTY",
            "Ninguna pregunta de este formulario aplica a este caso. Revisa la relación, el lugar y la actividad del caso, o elige otro formulario.",
        ));
    }
    let person = traza_cases::ident(tx.principal_id()?)?;
    let request_id = traza_cases::ident(&tx.id("kybrequest"))?;
    let task_id = traza_cases::ident(&format!("kyb-{request_id}"))?;
    let expires_at = tx.now() + chrono::TimeDelta::days(body.expires_in_days);

    let mut draft = Draft::from(&work);
    let title =
        format!("Recibir de {} el formulario {}", body.recipient.organization, form.content.name);
    let mut task = Task::new(task_id.clone(), Str::clip(title), person.clone());
    task.due_date = Some(expires_at.local_date());
    draft.content.tasks.try_push(task).map_err(|_| {
        Error::too_large("WORK_TASK_LIMIT", "Este caso ya tiene 100 tareas, que es el máximo.")
    })?;
    let revised = cases.append(tx, &work, draft, key, &command)?;

    let token = Pepper::token();
    let request = save(
        tx,
        &Request {
            schema_version: "kyb-request/1".into(),
            tenant_id: traza_cases::ident(tx.tenant()?)?,
            request_id,
            revision: 1,
            case_id: work.case_id.clone(),
            case_revision: revised.revision,
            task_id,
            template_id: form.template_id,
            template_revision: form.revision,
            template_sha256: form.sha256,
            template_name: form.content.name,
            purpose_notice: form.content.purpose_notice,
            retention_notice: form.content.retention_notice,
            attestation_text: form.content.attestation_text,
            context,
            requirements,
            recipient: body.recipient.clone(),
            purpose: body.purpose.clone(),
            delivery: "manual_capability_link".into(),
            email_delivery: "not_configured".into(),
            status: Status::Issued,
            expires_at,
            issued_by: person.clone(),
            issued_at: tx.now(),
            first_opened_at: None,
            last_opened_at: None,
            open_count: 0,
            submitted_at: None,
            receipt_id: None,
            submission_sha256: None,
            revoked_by: None,
            revoked_at: None,
            revocation_reason: Str::default(),
            updated_by: person.into_string(),
            updated_at: tx.now(),
            previous_sha256: None,
            sha256: unsealed()?,
        },
    )?;
    announce(tx, &request, &token, key, &command)?;
    let link = app.cfg.link(&format!("/submit#request={token}"));
    Ok(Issued { request, link, case_revision: revised.revision })
}

/// The facts of a case that decide what a form asks.
pub(crate) fn facts(work: &traza_cases::work::Revision) -> Context {
    let scope = &work.content.scope;
    Context {
        relationship: scope.relationship.clone(),
        jurisdiction: scope.jurisdiction.clone(),
        activity: scope.activity.clone(),
    }
}

/// Records a new request. Only the digest of its token is kept.
fn announce(tx: &Tx, request: &Request, token: &str, key: &Key, command: &str) -> Result<()> {
    tx.run(
        "INSERT INTO kyb_request_state (tenant_id, request_id, case_id, task_id, revision, status,
            token_hash, expires_at) VALUES (?, ?, ?, ?, 1, ?, ?, ?)",
        (
            &*request.tenant_id,
            &*request.request_id,
            &*request.case_id,
            &*request.task_id,
            request.status,
            sha256(token.as_bytes()),
            request.expires_at,
        ),
    )?;
    let left = (Resource::Request, request.request_id.as_str(), 1);
    receipt::keep(tx, key, command, "kyb.request.create", left)?;
    tx.audit(
        event("kyb.request_issued", "kyb:request", request)
            .meta("template_id", &request.template_id)
            .meta("template_revision", request.template_revision)
            .meta("template_sha256", &request.template_sha256)
            .meta("task_id", &request.task_id)
            .meta("expires_at", request.expires_at)
            .meta("delivery", &request.delivery)
            .meta("email_delivery", &request.email_delivery),
    )?;
    Ok(())
}

const REVOKED: &str = "Solicitud revocada antes del envío; el archivo no enviado se retira.";
const EXPIRED: &str = "Solicitud vencida sin envío; el archivo no enviado se retira.";

/// Closes a request that was not answered. Its link stops working at once.
pub fn revoke(tx: &Tx, id: &str, body: &Revoke, key: &Key) -> Result<RequestView> {
    tx.require("kyb:request")?;
    let command = request_hash(&format!("kyb.request.revoke:{id}"), body);
    if let Some(done) = receipt::find(tx, key.as_str(), &command)? {
        return Ok(view(tx, load(tx, id, Some(done.revision))?));
    }
    let prior = load(tx, id, None)?;
    folder::visible(tx, &prior.case_id)?;
    if prior.revision != body.expected_revision {
        return Err(Error::conflict(
            "KYB_REQUEST_VERSION_CONFLICT",
            "La otra empresa abrió la solicitud mientras la mirabas. Ábrela de nuevo.",
        ));
    }
    let closed = |why: &'static str| Err(Error::conflict("KYB_REQUEST_CLOSED", why));
    match prior.status {
        Status::Submitted => {
            return closed(
                "La otra empresa ya respondió. Abre la solicitud de nuevo para ver su respuesta.",
            );
        }
        Status::Revoked => return closed("Esta solicitud ya estaba anulada."),
        _ => {}
    }
    let mut next = chain::next(tx, &prior)?;
    next.status = Status::Revoked;
    next.revoked_by = Some(traza_cases::ident(tx.principal_id()?)?);
    next.revoked_at = Some(tx.now());
    next.revocation_reason = Str::clip(&*body.reason);
    let saved = save(tx, &next)?;
    let withdrawn = clear(tx, &saved, REVOKED)?;
    let left = (Resource::Request, id, saved.revision);
    receipt::keep(tx, key, &command, "kyb.request.revoke", left)?;
    tx.audit(
        event("kyb.request_revoked", "kyb:request", &saved)
            .meta("reason", &body.reason)
            .meta("withdrawn_uploads", withdrawn),
    )?;
    Ok(view(tx, saved))
}

/// Removes what an unanswered request left: its open sessions, its draft and the files nobody
/// handed in. While the case must be preserved only the sessions go, and [`tidy`] comes back for
/// the rest.
fn clear(tx: &Tx, request: &Request, reason: &str) -> Result<usize> {
    let of = (tx.tenant()?, request.request_id.as_str());
    tx.run("DELETE FROM kyb_portal_session WHERE tenant_id = ? AND request_id = ?", of)?;
    if intake::on_hold(tx, &request.case_id)? {
        return Ok(0);
    }
    tx.run("DELETE FROM kyb_submission_draft WHERE tenant_id = ? AND request_id = ?", of)?;
    let files: Vec<String> = tx.values(
        "SELECT document_id FROM document_state WHERE tenant_id = ? AND request_id = ?
           AND quarantine NOT IN ('deletion_pending', 'deleted') ORDER BY document_id",
        of,
    )?;
    for file in &files {
        intake::withdraw_unsent(tx, file, reason)?;
    }
    tx.run(
        "UPDATE kyb_request_state SET reconciled_at = ? WHERE tenant_id = ? AND request_id = ?",
        (tx.now(), of.0, of.1),
    )?;
    Ok(files.len())
}

/// Clears the requests that ran out of time, and the cancelled ones whose files had to wait.
pub(crate) async fn tidy(app: Shared) -> Result<()> {
    let system = Actor::system("kyb-requests");
    let due = app.db.read(&system, |tx| {
        tx.all(
            "SELECT tenant_id, request_id FROM kyb_request_state s
             WHERE reconciled_at IS NULL AND (status = 'revoked' OR status IN ('issued', 'opened')
                AND cpdi_utc_deadline(expires_at) <= cpdi_utc_deadline(?1))
               AND NOT EXISTS (SELECT 1 FROM lifecycle_hold h WHERE h.tenant_id = s.tenant_id
                AND h.case_id = s.case_id AND h.released_at IS NULL)
             ORDER BY expires_at, request_id LIMIT 20",
            [tx.now()],
            |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
        )
    })?;
    for (tenant, id) in due {
        let done = app.db.write(&system.within(&tenant), |tx| {
            let request = load(tx, &id, None)?;
            match request.standing(tx.now()) {
                Status::Revoked => clear(tx, &request, REVOKED).map(drop),
                Status::Expired => {
                    let withdrawn = clear(tx, &request, EXPIRED)?;
                    let verb = "internal:document_processing";
                    tx.audit(
                        event("kyb.request_expired", verb, &request)
                            .meta("withdrawn_uploads", withdrawn),
                    )
                    .map(drop)
                }
                _ => Ok(()),
            }
        });
        if let Err(error) = done {
            tracing::warn!(%error, request = id, "a closed request could not be cleared yet");
        }
    }
    Ok(())
}
