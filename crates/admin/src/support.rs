//! Requests for help: a conversation that only grows, each message sealed to the one before.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};
use traza_cases::{Cases, folder};
use traza_db::{Event, Key, Tx, sealed};
use traza_kit::{
    At, Check, Error, Identifier, Kind, Page, Result, Rule, Str, choice, rule, unchecked,
};
use traza_source::record::{self, Sealed};

use crate::{
    acting::{Acting, Place},
    feedback,
};

const RECEIPTS: &str = "support_operation";
/// Longest conversation entry with everything that travels around it.
const BYTES: usize = 32_768;

choice! {
    pub enum Category {
        Failure = "service_error" => "Algo falló en Traza",
        Data = "data_question" => "Una duda sobre un dato",
        Access = "access" => "Acceso o permisos",
        Usage = "usage" => "Consumo y límites",
        Other = "other" => "Otra cosa",
    }
}

choice! {
    pub enum State {
        Open = "open" => "Espera respuesta",
        Working = "in_progress" => "En atención",
        Waiting = "waiting_on_customer" => "Falta información",
        Resolved = "resolved" => "Resuelta",
        Closed = "closed" => "Cerrada",
    }
}

choice! {
    /// How whoever answers sorts the requests of everybody.
    pub enum Stage {
        Pending = "pendientes" => "Por responder",
        Waiting = "esperando" => "Falta información",
        Ended = "terminadas" => "Terminadas",
    }
}

impl Stage {
    pub const fn states(self) -> &'static [State] {
        match self {
            Self::Pending => &[State::Open, State::Working],
            Self::Waiting => &[State::Waiting],
            Self::Ended => &[State::Resolved, State::Closed],
        }
    }
}

choice! {
    pub enum Voice {
        Asked = "submission" => "Pidió ayuda",
        Answered = "operator_response" => "Respondió",
        Added = "requester_information" => "Agregó información",
    }
}

/// What a person asks for. It names the exact failure, the exact case, or both.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Submit {
    pub category: Category,
    pub summary: Str<3, 200>,
    pub description: Str<10, 4000>,
    #[serde(default)]
    pub trace_id: Option<Identifier>,
    #[serde(default)]
    pub case_id: Option<Identifier>,
    #[serde(default)]
    pub feedback_id: Option<Identifier>,
}

impl Check for Submit {
    fn check(&self) -> Result<(), Rule> {
        let bound = self.trace_id.is_some() || self.case_id.is_some();
        rule!(bound, "SUPPORT_BINDING_REQUIRED", "case_id");
        rule!(
            self.feedback_id.is_none() || self.case_id.is_some(),
            "SUPPORT_FEEDBACK_REQUIRES_CASE",
            "case_id"
        );
        rule!(
            self.trace_id.as_ref().is_none_or(|trace| trace.as_str().len() <= 128),
            "TEXT_TOO_LONG",
            "trace_id"
        );
        Ok(())
    }
}

/// An answer from whoever reads the requests.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Respond {
    pub expected_revision: i64,
    pub status: State,
    pub message: Str<3, 4000>,
}

/// Something more that the person who asked wants to say.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Inform {
    pub expected_revision: i64,
    pub message: Str<3, 4000>,
}
unchecked!(Respond, Inform);

/// What the workspace itself remembers about the reference that somebody gave.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TraceBinding {
    pub trace_id: String,
    /// `workspace_record`, or `reported_only` when nothing was found.
    pub status: String,
    pub record_kinds: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CaseBinding {
    pub case_id: String,
    pub revision: Option<i64>,
    pub sha256: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FeedbackBinding {
    pub feedback_id: String,
    pub revision: i64,
    pub sha256: String,
}

/// One message of the conversation.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Entry {
    pub kind: Voice,
    pub author_id: String,
    pub message: String,
}

/// A request as it stood after one message.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Request {
    pub schema_version: String,
    pub request_id: String,
    pub tenant_id: String,
    pub revision: i64,
    pub submission: Submit,
    pub trace_binding: Option<TraceBinding>,
    pub case_binding: Option<CaseBinding>,
    pub feedback_binding: Option<FeedbackBinding>,
    pub status: State,
    pub entry: Entry,
    pub submitted_by: String,
    pub updated_by: String,
    pub updated_at: At,
    pub previous_sha256: Option<String>,
    pub sha256: String,
}

/// Stored requests. The object repeats what the columns say, so an edited row does not open.
const READ: &str = "SELECT r.payload_json, r.sha256, json_object(
        'tenant_id', r.tenant_id, 'request_id', r.request_id, 'revision', r.revision,
        'status', r.status, 'submitted_by', r.submitted_by, 'updated_by', r.actor_id,
        'submission', json_set(json_extract(r.payload_json, '$.submission'),
            '$.case_id', r.case_id, '$.trace_id', r.trace_id),
        'previous_sha256', (SELECT p.sha256 FROM support_request_revision p
            WHERE p.tenant_id = r.tenant_id AND p.request_id = r.request_id
              AND p.revision = r.revision - 1))
    FROM support_request_revision r";
/// Keeps only the last message of each request.
const NEWEST: &str = "r.revision = (SELECT MAX(x.revision) FROM support_request_revision x
    WHERE x.tenant_id = r.tenant_id AND x.request_id = r.request_id)";
const WHEN: &str = "cpdi_utc_deadline(json_extract(r.payload_json, '$.updated_at'))";

fn open(rows: &[Sealed]) -> Result<Vec<Request>> {
    let damaged = || {
        Error::integrity(
            "SUPPORT_INTEGRITY_INVALID",
            "Una solicitud de ayuda cambió después de guardarse.",
        )
    };
    rows.iter().map(|row| row.open().ok_or_else(damaged)).collect()
}

/// The newest message of a request, or one exact earlier one.
pub fn get(by: &Acting, id: &str, revision: Option<i64>) -> Result<Request> {
    let rows = by.tx.all(
        &format!(
            "{READ} WHERE r.tenant_id = ?1 AND r.request_id = ?2 AND (?3 IS NULL OR r.revision = ?3)
               AND (?4 IS NULL OR r.submitted_by = ?4)
             ORDER BY r.revision DESC LIMIT 1"
        ),
        (by.tx.tenant()?, id, revision, by.only()),
        Sealed::from_row,
    )?;
    open(&rows)?.pop().ok_or_else(|| {
        Error::missing("SUPPORT_REQUEST_NOT_FOUND", "Esa solicitud de ayuda no existe.")
    })
}

/// Requests as they stand, by identifier. People see their own.
pub fn list(by: &Acting, after: Option<&str>, limit: usize) -> Result<Page<Request>> {
    let items = open(&by.tx.all(
        &format!(
            "{READ} WHERE r.tenant_id = ?1 AND r.request_id > ?2
               AND (?3 IS NULL OR r.submitted_by = ?3) AND {NEWEST}
             ORDER BY r.request_id LIMIT ?4"
        ),
        (by.tx.tenant()?, after.unwrap_or_default(), by.only(), limit as i64 + 1),
        Sealed::from_row,
    )?)?;
    Ok(record::page(items, limit, |last| last.request_id.clone()))
}

/// Messages of a request, newest first.
pub fn history(by: &Acting, id: &str, before: Option<i64>, limit: usize) -> Result<Page<Request>> {
    get(by, id, None)?;
    let items = open(&by.tx.all(
        &format!(
            "{READ} WHERE r.tenant_id = ?1 AND r.request_id = ?2 AND (?3 IS NULL OR r.revision < ?3)
             ORDER BY r.revision DESC LIMIT ?4"
        ),
        (by.tx.tenant()?, id, before, limit as i64 + 1),
        Sealed::from_row,
    )?)?;
    Ok(record::page(items, limit, |last| last.revision.to_string()))
}

/// What this person asked, the latest movement first.
pub fn mine(by: &Acting, cursor: Option<&str>, limit: usize) -> Result<Page<Request>> {
    let scope = format!("support-mine:{}:{}", by.tx.tenant()?, by.person);
    let from = Place::after(cursor, &scope)?;
    let items = open(&by.tx.all(
        &format!(
            "{READ} WHERE r.tenant_id = ?1 AND r.submitted_by = ?2 AND {NEWEST}
               AND (?3 IS NULL OR ({WHEN}, r.request_id) < (?3, ?4))
             ORDER BY {WHEN} DESC, r.request_id DESC LIMIT ?5"
        ),
        (by.tx.tenant()?, &by.person, from.instant, from.id, limit as i64 + 1),
        Sealed::from_row,
    )?)?;
    Ok(Page::from_rows(items, limit, &scope, place))
}

/// The request that already exists about each of these failures, by its reference. People see
/// their own.
pub fn about(by: &Acting, traces: &[&str]) -> Result<BTreeMap<String, String>> {
    let rows = by.tx.all(
        "SELECT trace_id, MAX(request_id) FROM support_request_revision
         WHERE tenant_id = ?1 AND revision = 1 AND (?3 IS NULL OR submitted_by = ?3)
           AND trace_id IN (SELECT value FROM json_each(?2))
         GROUP BY trace_id",
        (by.tx.tenant()?, serde_json::to_string(traces)?, by.only()),
        |row| Ok((row.get(0)?, row.get(1)?)),
    )?;
    Ok(rows.into_iter().collect())
}

fn place(request: &Request) -> Vec<String> {
    vec![request.updated_at.stamp(), request.request_id.clone()]
}

/// Requests of every workspace. The ones that wait for an answer come oldest first, and the
/// others by their latest movement.
pub fn queue(tx: &Tx, stage: Stage, cursor: Option<&str>, limit: usize) -> Result<Page<Request>> {
    tx.require("support:triage")?;
    let scope = format!("support-queue:{stage}");
    let from = Place::after(cursor, &scope)?;
    let (next, order) = if stage == Stage::Pending { (">", "ASC") } else { ("<", "DESC") };
    let items = open(&tx.all(
        &format!(
            "{READ} WHERE r.status IN (SELECT value FROM json_each(?1)) AND {NEWEST}
               AND (?2 IS NULL OR ({WHEN}, r.request_id) {next} (?2, ?3))
             ORDER BY {WHEN} {order}, r.request_id {order} LIMIT ?4"
        ),
        (serde_json::to_string(stage.states())?, from.instant, from.id, limit as i64 + 1),
        Sealed::from_row,
    )?)?;
    Ok(Page::from_rows(items, limit, &scope, place))
}

/// How many requests of every workspace are at each stage.
pub fn queued(tx: &Tx, stage: Stage) -> Result<i64> {
    tx.require("support:triage")?;
    tx.count(
        &format!(
            "SELECT COUNT(*) FROM support_request_revision r
             WHERE r.status IN (SELECT value FROM json_each(?)) AND {NEWEST}"
        ),
        [serde_json::to_string(stage.states())?],
    )
}

/// The workspace where a request lives. Only whoever answers everybody reaches other ones.
pub fn home(tx: &Tx, id: &str) -> Result<String> {
    if tx.can("support:triage") {
        let sql = "SELECT tenant_id FROM support_request_revision WHERE request_id = ? LIMIT 1";
        if let Some(tenant) = tx.value(sql, [id])? {
            return Ok(tenant);
        }
    }
    tx.tenant().map(Into::into)
}

/// What a command with this key already produced.
pub fn operation(by: &Acting, key: &str, request: &str) -> Result<Option<Request>> {
    let differs = || {
        Error::conflict("SUPPORT_OPERATION_MISMATCH", "Esa clave ya se usó para otra solicitud.")
    };
    let Some((action, id, revision)) = record::receipt(by.tx, RECEIPTS, key, request, differs)?
    else {
        return Ok(None);
    };
    if action == "respond" {
        answering(by)?;
    }
    get(by, &id, Some(revision)).map(Some)
}

fn answering(by: &Acting) -> Result<()> {
    if by.answers { Ok(()) } else { by.tx.require("support:triage") }
}

pub fn submit(by: &Acting, cases: &Cases, body: &Submit, key: &Key) -> Result<Request> {
    let request = record::request("submit", body);
    if let Some(done) = operation(by, key.as_str(), &request)? {
        return Ok(done);
    }
    let tx = by.tx;
    let case = body.case_id.as_deref();
    let first = Request {
        schema_version: "support-request/1".into(),
        request_id: tx.id("support"),
        tenant_id: tx.tenant()?.into(),
        revision: 0,
        trace_binding: body.trace_id.as_deref().map(|trace| known(tx, trace)).transpose()?,
        case_binding: case.map(|case| standing(tx, cases, case)).transpose()?,
        feedback_binding: body
            .feedback_id
            .as_deref()
            .map(|id| reported(tx, cases, id, case))
            .transpose()?,
        submission: body.clone(),
        status: State::Open,
        entry: Entry {
            kind: Voice::Asked,
            author_id: by.person.clone(),
            message: body.description.to_string(),
        },
        submitted_by: by.person.clone(),
        updated_by: String::new(),
        updated_at: tx.now(),
        previous_sha256: None,
        sha256: String::new(),
    };
    append(by, ("submit", key, &request), first)
}

pub fn respond(by: &Acting, id: &str, body: &Respond, key: &Key) -> Result<Request> {
    answering(by)?;
    let request = record::request(&format!("respond:{id}"), body);
    if let Some(done) = operation(by, key.as_str(), &request)? {
        return Ok(done);
    }
    let prior = current(by, id, body.expected_revision)?;
    let entry = Entry {
        kind: Voice::Answered,
        author_id: by.person.clone(),
        message: body.message.to_string(),
    };
    append(by, ("respond", key, &request), Request { status: body.status, entry, ..prior })
}

/// Adds what the person who asked still has to say. It puts a request that was waiting for them
/// back in the queue.
pub fn inform(by: &Acting, id: &str, body: &Inform, key: &Key) -> Result<Request> {
    let request = record::request(&format!("inform:{id}"), body);
    if let Some(done) = operation(by, key.as_str(), &request)? {
        return Ok(done);
    }
    let prior = current(by, id, body.expected_revision)?;
    if prior.submitted_by != by.person {
        return Err(Error::forbidden(
            "SUPPORT_REQUESTER_ONLY",
            "Solo quien pidió la ayuda puede agregar información.",
        ));
    }
    let status = match prior.status {
        State::Closed => {
            return Err(Error::invalid(
                "SUPPORT_REQUEST_CLOSED",
                "Esta solicitud ya se cerró. Pide ayuda de nuevo.",
            ));
        }
        State::Waiting | State::Resolved => State::Open,
        State::Open | State::Working => prior.status,
    };
    let entry = Entry {
        kind: Voice::Added,
        author_id: by.person.clone(),
        message: body.message.to_string(),
    };
    append(by, ("inform", key, &request), Request { status, entry, ..prior })
}

/// The request as the person saw it before writing.
fn current(by: &Acting, id: &str, expected: i64) -> Result<Request> {
    let prior = get(by, id, None)?;
    if prior.revision == expected {
        return Ok(prior);
    }
    Err(Error::conflict(
        "SUPPORT_VERSION_CONFLICT",
        "Alguien escribió en esta solicitud mientras la leías. Ábrela de nuevo antes de enviar.",
    ))
}

/// Saves the next message. Its number, its author, its instant and its seal come from here.
fn append(
    by: &Acting,
    (action, key, command): (&str, &Key, &str),
    mut next: Request,
) -> Result<Request> {
    let tx = by.tx;
    next.previous_sha256 = (next.revision > 0).then(|| next.sha256.clone());
    next.revision += 1;
    next.updated_by.clone_from(&by.person);
    next.updated_at = tx.now();
    let (payload, sha256) = sealed(&next, "sha256")?;
    next.sha256 = sha256;
    if payload.len() > BYTES {
        return Err(Error::invalid(
            "SUPPORT_TOO_LARGE",
            "Es demasiado largo. Cuéntalo con menos texto.",
        ));
    }
    tx.run(
        "INSERT INTO support_request_revision VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            &next.tenant_id,
            &next.request_id,
            next.revision,
            next.status,
            &next.submitted_by,
            &next.updated_by,
            &next.submission.case_id,
            &next.submission.trace_id,
            &next.sha256,
            payload,
        ),
    )?;
    record::remember(tx, RECEIPTS, key, command, (action, &next.request_id, next.revision))?;
    let verb = if action == "respond" { "support:triage" } else { "support:write" };
    let kind = format!("support_request.{action}");
    by.audit(
        Event::new(&kind, verb, "support_request", &next.request_id)
            .reason("customer_support_request")
            .meta("revision", next.revision)
            .meta("status", next.status)
            .meta("sha256", &next.sha256),
    )?;
    Ok(next)
}

/// Looks for a reference among what the workspace keeps.
fn known(tx: &Tx, trace: &str) -> Result<TraceBinding> {
    const PLACES: [(&str, &str); 3] = [
        ("usage_attempt", "SELECT 1 FROM usage_attempt WHERE tenant_id = ? AND trace_id = ?"),
        (
            "request_failure",
            "SELECT 1 FROM support_request_failure WHERE tenant_id = ? AND trace_id = ?",
        ),
        (
            "audit_event",
            "SELECT 1 FROM audit_audit_event
             WHERE tenant_scope = ? AND json_extract(payload_json, '$.trace_id') = ?",
        ),
    ];
    let mut record_kinds = Vec::new();
    for (kind, sql) in PLACES {
        if tx.exists(sql, (tx.tenant()?, trace))? {
            record_kinds.push(kind.to_owned());
        }
    }
    let status = if record_kinds.is_empty() { "reported_only" } else { "workspace_record" };
    Ok(TraceBinding { trace_id: trace.into(), status: status.into(), record_kinds })
}

/// The exact version of the case that the person was looking at.
fn standing(tx: &Tx, cases: &Cases, case: &str) -> Result<CaseBinding> {
    tx.require("case:read")?;
    folder::visible(tx, case)?;
    let (revision, sha256) = match cases.get(tx, case, None) {
        Ok(work) => (Some(work.revision), Some(work.sha256.to_string())),
        Err(error) if error.kind() == Kind::NotFound => (None, None),
        Err(error) => return Err(error),
    };
    Ok(CaseBinding { case_id: case.into(), revision, sha256 })
}

fn reported(tx: &Tx, cases: &Cases, id: &str, case: Option<&str>) -> Result<FeedbackBinding> {
    let report = feedback::get(tx, cases, id, None)?;
    if case != Some(report.submission.case_id.as_str()) {
        return Err(Error::conflict("SUPPORT_FEEDBACK_MISMATCH", "Ese reporte es de otro caso."));
    }
    Ok(FeedbackBinding {
        feedback_id: report.feedback_id,
        revision: report.revision,
        sha256: report.sha256,
    })
}
