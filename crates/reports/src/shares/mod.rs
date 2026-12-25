//! Links that let someone outside the workspace read one report for a while.
//!
//! A link opens the exact files it was made for and nothing else. It stops opening when its time
//! ends, when someone withdraws it, when the report or its case can no longer be read, and when
//! whoever made it could no longer share it today. Its secret is shown once and never stored.

pub mod api;
pub(crate) mod guest;
mod links;
pub(crate) mod visitor;

pub use links::{Link, Standing, links, open_in};

use chrono::TimeDelta;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_cases::{Cases, folder, ident, request_hash};
use traza_db::{Event, Key, Pepper, Row, Tx, rusqlite};
use traza_kit::{
    At, Check, Digest, Error, Identifier, List, Result, Rule, Str, canonical, choice, rule, sha256,
    unchecked,
};

use crate::{
    covered,
    issued::{self, COVERED, FileKind, ReportFile, State},
};

choice! {
    /// The files of a report that may leave the workspace. Its data and its sources never do.
    pub enum Kind {
        Pdf = "pdf" => "PDF",
        Html = "html" => "Página web",
    }
}

impl From<Kind> for FileKind {
    fn from(kind: Kind) -> Self {
        match kind {
            Kind::Pdf => Self::Pdf,
            Kind::Html => Self::Html,
        }
    }
}

/// One file as it was when the link was made.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SharedFile {
    pub kind: Kind,
    pub sha256: Digest,
    pub size_bytes: u64,
}

/// Which covered copy a link opens. It never says what was covered.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Extract {
    pub derivative_sha256: Digest,
    pub parent_input_sha256: Digest,
    pub policy_sha256: Digest,
    pub field_count: usize,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Share {
    pub share_id: Identifier,
    pub tenant_id: Identifier,
    pub case_id: Identifier,
    pub report_id: Identifier,
    pub case_revision: i64,
    pub report_version: i64,
    pub title: String,
    /// Who it is for and why. The other person never sees these two.
    pub audience: String,
    pub rationale: String,
    pub artifacts: Vec<SharedFile>,
    pub created_by: Identifier,
    pub created_at: At,
    pub expires_at: At,
    #[serde(default)]
    pub revoked_at: Option<At>,
    #[serde(default)]
    pub derivative: Option<Extract>,
}

pub type Reason = Str<10, 2000>;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct NewShare {
    pub report_id: Str<1, 160>,
    pub expected_case_revision: i64,
    pub title: Str<1, 160>,
    pub audience: Str<3, 500>,
    pub rationale: Reason,
    pub artifact_kinds: List<Kind, 2>,
    #[serde(default = "one_day")]
    pub expires_in_hours: i64,
    pub full_report_acknowledged: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub expected_report_version: Option<i64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub expected_derivative_sha256: Option<Digest>,
}

const fn one_day() -> i64 {
    24
}

impl Check for NewShare {
    fn check(&self) -> Result<(), Rule> {
        let hours = self.expires_in_hours;
        rule!(self.expected_case_revision >= 1, "REVISION_INVALID", "expected_case_revision");
        rule!(!self.artifact_kinds.is_empty(), "LIST_EMPTY", "artifact_kinds");
        rule!((1..=168).contains(&hours), "SHARE_HOURS_INVALID", "expires_in_hours");
        rule!(self.full_report_acknowledged, "SHARE_REVIEW_REQUIRED", "full_report_acknowledged");
        rule!(
            self.expected_report_version.is_none_or(|version| version >= 0),
            "REPORT_VERSION_INVALID",
            "expected_report_version"
        );
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Withdraw {
    pub reason: Reason,
}
unchecked!(Withdraw);

/// A new link with its secret, the only time the secret is known.
#[derive(Serialize)]
pub struct Created {
    pub share: Share,
    pub token: String,
}

/// Makes a link to one finished report, as it is now.
pub fn create(tx: &Tx, cases: &Cases, case: &str, body: &NewShare, key: &Key) -> Result<Created> {
    let (state, derivative) = reviewed(tx, cases, case, body)?;
    let request = creation(case, body)?;
    if repeated(tx, key, &request)?.is_some() {
        return Err(Error::conflict(
            "SHARE_SECRET_ALREADY_ISSUED",
            "Ese enlace ya se creó y solo se muestra una vez. Si no lo copiaste, retíralo y crea otro.",
        ));
    }
    let share = Share {
        share_id: ident(&tx.id("share"))?,
        tenant_id: ident(tx.tenant()?)?,
        case_id: ident(case)?,
        report_id: ident(&body.report_id)?,
        case_revision: body.expected_case_revision,
        report_version: state.version,
        title: body.title.to_string(),
        audience: body.audience.to_string(),
        rationale: body.rationale.to_string(),
        artifacts: chosen(&state, &body.artifact_kinds)?,
        created_by: ident(tx.principal_id()?)?,
        created_at: tx.now(),
        expires_at: tx.now() + TimeDelta::hours(body.expires_in_hours),
        revoked_at: None,
        derivative,
    };
    let token = Pepper::token();
    keep(tx, &share, &token)?;
    tx.audit(
        event("report_share_created", &share)
            .meta("report_id", &share.report_id)
            .meta("case_revision", share.case_revision)
            .meta("artifact_kinds", &body.artifact_kinds)
            .meta("audience", &share.audience)
            .meta("rationale", &share.rationale),
    )?;
    remember(tx, key, &request, &share)?;
    Ok(Created { share, token })
}

/// The report someone read before sharing it, if it is still exactly that one.
fn reviewed(
    tx: &Tx,
    cases: &Cases,
    case: &str,
    body: &NewShare,
) -> Result<(State, Option<Extract>)> {
    tx.require("report:share")?;
    folder::visible(tx, case)?;
    tx.require("case:read")?;
    let bound = issued::bound(tx, &body.report_id)?
        .filter(|bound| bound.case_id == case)
        .ok_or_else(|| Error::missing("REPORT_NOT_FOUND", "Este caso no tiene ese informe."))?;
    if bound.revision != body.expected_case_revision {
        return Err(changed("SHARE_REVISION_MISMATCH"));
    }
    let (state, _) = issued::state(tx, cases, &body.report_id)?;
    if !state.status.done() || state.result.is_none() {
        return Err(Error::invalid(
            "SHARE_REPORT_NOT_READY",
            "Este informe todavía no tiene archivos para compartir.",
        ));
    }
    let extract = extract(tx, &state)?;
    // Whoever shares a covered copy must say which one they read.
    let version = body.expected_report_version;
    if version.map_or(extract.is_some(), |version| version != state.version) {
        return Err(changed("SHARE_VERSION_MISMATCH"));
    }
    let known = extract.as_ref().map(|extract| &extract.derivative_sha256);
    if body.expected_derivative_sha256.as_ref() != known {
        return Err(changed("SHARE_DERIVATIVE_MISMATCH"));
    }
    Ok((state, extract))
}

fn keep(tx: &Tx, share: &Share, token: &str) -> Result<()> {
    tx.run(
        "INSERT INTO lifecycle_report_share VALUES (?, ?, ?, ?, ?, ?, NULL, ?)",
        (
            &*share.share_id,
            &*share.tenant_id,
            &*share.case_id,
            &*share.report_id,
            sha256(token),
            share.expires_at,
            canonical(share),
        ),
    )?;
    Ok(())
}

/// The files that were asked for, checked one by one.
fn chosen(state: &State, kinds: &[Kind]) -> Result<Vec<SharedFile>> {
    let files: Vec<_> = state
        .result
        .iter()
        .flat_map(|result| &result.artifacts)
        .filter_map(|file| Some((Kind::parse(file.kind.as_str())?, file)))
        .filter(|(kind, _)| kinds.contains(kind))
        .collect();
    if files.len() != kinds.len() {
        return Err(Error::invalid(
            "SHARE_ARTIFACT_INVALID",
            "Este informe no tiene los archivos que pediste compartir.",
        ));
    }
    files.into_iter().map(|(kind, file)| described(kind, file)).collect()
}

fn described(kind: Kind, file: &ReportFile) -> Result<SharedFile> {
    if file.object.sha256 != file.artifact_hash {
        return Err(Error::invalid(
            "SHARE_ARTIFACT_INTEGRITY",
            "El registro de este archivo está dañado, así que no se puede compartir.",
        ));
    }
    if file.object.size_bytes > FileKind::from(kind).limit() {
        return Err(Error::invalid(
            "SHARE_ARTIFACT_BOUND",
            "El archivo es demasiado grande para compartirlo con un enlace.",
        ));
    }
    Ok(SharedFile {
        kind,
        sha256: Digest::new(&file.artifact_hash.hex_digest).map_err(Error::internal)?,
        size_bytes: file.object.size_bytes,
    })
}

/// What a link to a covered copy is tied to. Nothing for an original.
fn extract(tx: &Tx, state: &State) -> Result<Option<Extract>> {
    if state.template_code != COVERED {
        return Ok(None);
    }
    let receipt = covered::receipt(tx, &state.report_id)?;
    Ok(Some(Extract {
        derivative_sha256: receipt.sha256,
        parent_input_sha256: receipt.parent.input_sha256,
        policy_sha256: receipt.policy_sha256,
        field_count: receipt.field_ids.len(),
    }))
}

fn changed(code: &'static str) -> Error {
    Error::conflict(code, "El informe cambió desde que lo revisaste. Ábrelo de nuevo y compártelo.")
}

/// Ends a link. Whoever has the report open loses it too.
pub fn withdraw(tx: &Tx, share: &str, body: &Withdraw, key: &Key) -> Result<Share> {
    tx.require("report:share")?;
    let request = request_hash("share.revoke", &json!({"share_id": share, "reason": body.reason}));
    if let Some(known) = repeated(tx, key, &request)? {
        return Ok(known);
    }
    let found = get(tx, share)?;
    if found.revoked_at.is_none() {
        tx.run(
            "UPDATE lifecycle_report_share SET revoked_at = ? WHERE tenant_id = ? AND share_id = ?",
            (tx.now(), tx.tenant()?, share),
        )?;
        tx.audit(event("report_share_revoked", &found).meta("reason", &body.reason))?;
    }
    let share = get(tx, share)?;
    remember(tx, key, &request, &share)?;
    Ok(share)
}

/// Ends every link to a report whose files are going away, and closes it wherever it is open.
pub(crate) fn end(tx: &Tx, report: &str) -> Result<()> {
    let of = (tx.now(), tx.tenant()?, report);
    tx.run(
        "UPDATE lifecycle_share_session SET revoked_at = ?1 WHERE revoked_at IS NULL AND share_id IN
            (SELECT share_id FROM lifecycle_report_share WHERE tenant_id = ?2 AND report_id = ?3)",
        of,
    )?;
    tx.run(
        "UPDATE lifecycle_report_share SET revoked_at = ?1
         WHERE tenant_id = ?2 AND report_id = ?3 AND revoked_at IS NULL",
        of,
    )?;
    Ok(())
}

const ROW: &str = "SELECT payload_json, revoked_at FROM lifecycle_report_share";
const NEWEST: &str = "ORDER BY json_extract(payload_json, '$.created_at') DESC, share_id";

fn row(row: &Row<'_>) -> rusqlite::Result<(String, Option<At>)> {
    Ok((row.get(0)?, row.get(1)?))
}

/// A stored link. Its withdrawal lives in a column of its own.
fn read((payload, revoked_at): (String, Option<At>)) -> Result<Share> {
    let share: Share = serde_json::from_str(&payload).map_err(|_| {
        Error::integrity("SHARE_RECORD_INVALID", "El registro de este enlace está dañado.")
    })?;
    Ok(Share { revoked_at, ..share })
}

pub fn get(tx: &Tx, share: &str) -> Result<Share> {
    tx.require("report:share")?;
    tx.one(&format!("{ROW} WHERE tenant_id = ? AND share_id = ?"), (tx.tenant()?, share), row)?
        .map(read)
        .ok_or_else(|| Error::missing("SHARE_NOT_FOUND", "Ese enlace no existe en tu espacio."))?
}

/// The links of a case, also of one that nobody can open any more.
pub fn list(tx: &Tx, case: &str, limit: usize, offset: i64) -> Result<Vec<Share>> {
    tx.require("report:share")?;
    let tenant = tx.tenant()?;
    if !tx.exists("SELECT 1 FROM cases_case WHERE tenant_id = ? AND case_id = ?", (tenant, case))? {
        return Err(Error::missing("CASE_NOT_FOUND", "Ese caso no existe o no tienes acceso."));
    }
    let rows = tx.all(
        &format!("{ROW} WHERE tenant_id = ? AND case_id = ? {NEWEST} LIMIT ? OFFSET ?"),
        (tenant, case, limit as i64, offset),
        row,
    )?;
    rows.into_iter().map(read).collect()
}

/// How the holder of a link appears in the history. Nobody knows who that person is.
fn guest_id(share: &Share) -> String {
    format!("share:{}", share.share_id)
}

fn event(kind: &str, share: &Share) -> Event {
    Event::new(kind, "case:lifecycle", "case_lifecycle", &share.case_id)
        .reason("private_lifecycle")
        .meta("share_id", &share.share_id)
}

/// The command that made a link, as the earlier application identified it.
fn creation(case: &str, body: &NewShare) -> Result<String> {
    let mut action = serde_json::to_value(body)?;
    action["case_id"] = Value::from(case);
    Ok(request_hash("share.create", &action))
}

fn repeated(tx: &Tx, key: &Key, request: &str) -> Result<Option<Share>> {
    let known = tx.one(
        "SELECT principal_id, request_hash, payload_json FROM lifecycle_operation
         WHERE tenant_id = ? AND key_hash = ?",
        (tx.tenant()?, sha256(key.as_str())),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?, row.get::<_, String>(2)?)),
    )?;
    let Some((person, stored, payload)) = known else { return Ok(None) };
    if person != tx.principal_id()? || stored != request {
        return Err(Error::conflict(
            "LIFECYCLE_KEY_CONFLICT",
            "Esa clave ya se usó para una solicitud distinta.",
        ));
    }
    Ok(Some(serde_json::from_str(&payload)?))
}

fn remember(tx: &Tx, key: &Key, request: &str, share: &Share) -> Result<()> {
    tx.run(
        "INSERT INTO lifecycle_operation VALUES (?, ?, ?, ?, ?)",
        (tx.tenant()?, sha256(key.as_str()), tx.principal_id()?, request, canonical(share)),
    )?;
    Ok(())
}
