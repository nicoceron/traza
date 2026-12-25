//! Where a report stands, as it is stored.

use serde::{Deserialize, Serialize};
use serde_json::Value;
use traza_db::{HashRef, Key, Tx};
use traza_kit::{At, Error, Result, canonical, choice, digest};

use crate::files::Stored;

choice! {
    pub enum Status {
        Pending = "pending" => "En espera",
        Running = "running" => "Preparándose",
        Draft = "draft" => "En borrador",
        Ready = "ready_for_review" => "Listo",
        Released = "released" => "Publicado",
        Failed = "failed" => "No salió",
    }
}

impl Status {
    /// Its files are there to open.
    pub const fn done(self) -> bool {
        matches!(self, Self::Ready | Self::Released)
    }

    /// Nothing else will happen to it.
    pub const fn settled(self) -> bool {
        self.done() || matches!(self, Self::Failed)
    }
}

choice! {
    /// The four files of a report: what it says as data, what supports it, and the two that
    /// people read.
    pub enum FileKind {
        Input = "input_json" => "Datos",
        Evidence = "evidence_json" => "Soportes",
        Html = "html" => "Página",
        Pdf = "pdf" => "PDF",
    }
}

impl FileKind {
    pub const fn media(self) -> &'static str {
        match self {
            Self::Input | Self::Evidence => "application/json",
            Self::Html => "text/html; charset=utf-8",
            Self::Pdf => "application/pdf",
        }
    }

    pub const fn extension(self) -> &'static str {
        match self {
            Self::Input | Self::Evidence => "json",
            Self::Html => "html",
            Self::Pdf => "pdf",
        }
    }

    /// Largest file of this kind that is served.
    pub const fn limit(self) -> u64 {
        match self {
            Self::Pdf => 25_000_000,
            _ => 2_000_000,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReportFile {
    pub kind: FileKind,
    pub object: Stored,
    pub artifact_hash: HashRef,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReportResult {
    pub report_id: String,
    pub status: Status,
    pub input_hash: HashRef,
    pub artifacts: Vec<ReportFile>,
    pub warnings: Vec<String>,
    pub completed_at: At,
}

impl ReportResult {
    pub fn file(&self, kind: FileKind) -> Option<&ReportFile> {
        self.artifacts.iter().find(|file| file.kind == kind)
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct State {
    pub report_id: String,
    pub tenant_id: String,
    pub requested_by: String,
    pub template_code: String,
    pub template_version: i64,
    pub parameters_hash: HashRef,
    pub status: Status,
    /// The run that prepares it. Runs of the earlier scheduler keep their own name.
    #[serde(default)]
    pub dagster_run_id: Option<String>,
    #[serde(default)]
    pub result: Option<ReportResult>,
    #[serde(default)]
    pub safe_error_code: Option<String>,
    pub created_at: At,
    pub updated_at: At,
    pub version: i64,
}

impl State {
    pub fn file(&self, kind: FileKind) -> Option<&ReportFile> {
        self.result.as_ref()?.file(kind)
    }
}

/// What was asked, kept next to the state so a restart can finish it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    pub report_id: String,
    pub template_code: String,
    pub template_version: i64,
    pub tenant_id: String,
    pub requested_by: String,
    #[serde(default = "spanish")]
    pub locale: String,
    pub parameters: Value,
}

fn spanish() -> String {
    "es-CO".into()
}

impl Request {
    pub fn new(
        tx: &Tx,
        report: &str,
        template: &str,
        version: i64,
        locale: &str,
        parameters: Value,
    ) -> Result<Self> {
        Ok(Self {
            report_id: report.into(),
            template_code: template.into(),
            template_version: version,
            tenant_id: tx.tenant()?.into(),
            requested_by: tx.principal_id()?.into(),
            locale: locale.into(),
            parameters,
        })
    }
}

/// Stores a request, or returns what the same key already asked for.
pub(crate) fn create(tx: &Tx, request: &Request, key: &Key) -> Result<State> {
    tx.require("report:create")?;
    let (hash, key) = (digest(request), digest(&key.as_str()));
    let known = tx.one(
        "SELECT request_hash, payload_json FROM reports_report_request
         WHERE tenant_id = ? AND idempotency_key_hash = ?",
        (tx.tenant()?, &key),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
    )?;
    if let Some((known, payload)) = known {
        if known != hash {
            return Err(Error::conflict(
                "CONFLICT",
                "Esa clave ya se usó para pedir un informe distinto.",
            ));
        }
        return Ok(read(&payload)?.0);
    }
    let state = State {
        report_id: request.report_id.clone(),
        tenant_id: request.tenant_id.clone(),
        requested_by: request.requested_by.clone(),
        template_code: request.template_code.clone(),
        template_version: request.template_version,
        parameters_hash: HashRef::new(digest(&request.parameters)),
        status: Status::Pending,
        dagster_run_id: None,
        result: None,
        safe_error_code: None,
        created_at: tx.now(),
        updated_at: tx.now(),
        version: 0,
    };
    tx.run(
        "INSERT INTO reports_report_request VALUES (?, ?, ?, ?, ?, 'pending', 0, ?, ?)",
        (
            &state.report_id,
            &state.tenant_id,
            &state.requested_by,
            key,
            hash,
            tx.now(),
            write(&state, request)?,
        ),
    )?;
    Ok(state)
}

fn write(state: &State, request: &Request) -> Result<String> {
    let mut payload = serde_json::to_value(state)?;
    payload["_request"] = serde_json::to_value(request)?;
    Ok(canonical(&payload))
}

/// The state and the request behind it, checked against each other.
pub(crate) fn read(payload: &str) -> Result<(State, Request)> {
    let mut payload: Value = serde_json::from_str(payload).map_err(|_| damaged())?;
    let request = payload.as_object_mut().and_then(|all| all.remove("_request"));
    let request: Request =
        serde_json::from_value(request.ok_or_else(damaged)?).map_err(|_| damaged())?;
    let state: State = serde_json::from_value(payload).map_err(|_| damaged())?;
    let same = state.report_id == request.report_id
        && state.tenant_id == request.tenant_id
        && state.parameters_hash.hex_digest == digest(&request.parameters);
    if same { Ok((state, request)) } else { Err(damaged()) }
}

pub(crate) fn load(tx: &Tx, report: &str) -> Result<(State, Request)> {
    let row = tx.one(
        "SELECT request_hash, payload_json FROM reports_report_request
         WHERE tenant_id = ? AND report_id = ?",
        (tx.tenant()?, report),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
    )?;
    let (hash, payload) =
        row.ok_or_else(|| Error::missing("NOT_FOUND", "Ese informe no existe en tu espacio."))?;
    let found = read(&payload)?;
    if digest(&found.1) == hash { Ok(found) } else { Err(damaged()) }
}

/// Moves a report forward. Each step is one new version of the same row.
fn advance(
    tx: &Tx,
    report: &str,
    change: impl FnOnce(&mut State) -> Result<bool>,
) -> Result<State> {
    let (mut state, request) = load(tx, report)?;
    super::available(tx, report)?;
    let before = state.version;
    if !change(&mut state)? {
        return Ok(state);
    }
    state.updated_at = tx.now();
    state.version = before + 1;
    tx.run_one(
        "UPDATE reports_report_request SET status = ?, version = ?, updated_at = ?,
            payload_json = ?
         WHERE tenant_id = ? AND report_id = ? AND version = ?",
        (
            state.status.as_str(),
            state.version,
            state.updated_at,
            write(&state, &request)?,
            tx.tenant()?,
            report,
            before,
        ),
        misplaced,
    )?;
    Ok(state)
}

pub(crate) fn start(tx: &Tx, report: &str, run: &str) -> Result<State> {
    advance(tx, report, |state| match state.status {
        Status::Running if state.dagster_run_id.as_deref() == Some(run) => Ok(false),
        Status::Pending => {
            state.status = Status::Running;
            state.dagster_run_id = Some(run.into());
            Ok(true)
        }
        _ => Err(misplaced()),
    })
}

pub(crate) fn complete(tx: &Tx, result: ReportResult) -> Result<State> {
    let report = result.report_id.clone();
    advance(tx, &report, |state| match state.status {
        Status::Pending | Status::Running => {
            state.status = result.status;
            state.result = Some(result);
            Ok(true)
        }
        _ if state.result.as_ref() == Some(&result) => Ok(false),
        _ => Err(misplaced()),
    })
}

pub(crate) fn fail(tx: &Tx, report: &str, code: &str) -> Result<State> {
    advance(tx, report, |state| match state.status {
        Status::Failed if state.safe_error_code.as_deref() == Some(code) => Ok(false),
        Status::Ready | Status::Released => Err(misplaced()),
        _ => {
            state.status = Status::Failed;
            state.safe_error_code = Some(code.into());
            Ok(true)
        }
    })
}

fn misplaced() -> Error {
    Error::conflict("INVALID_STATE_TRANSITION", "Ese informe ya cambió de estado. Ábrelo de nuevo.")
}

fn damaged() -> Error {
    Error::integrity("REPORT_REQUEST_ENVELOPE_INVALID", "El registro de este informe está dañado.")
}
