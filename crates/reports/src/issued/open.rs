//! Reading a finished report. Its files are checked against their digest every time.

use traza_cases::{Cases, work::Revision};
use traza_db::Tx;
use traza_kit::{Error, Result};
use traza_web::{App, Caller};

use super::{Bound, FileKind, Input, ReportFile, State, bound, state};
use crate::files::Files;

/// One file of a report, exactly as it was issued.
pub struct Copy {
    pub kind: FileKind,
    pub sha256: String,
    pub bytes: Vec<u8>,
}

/// A finished report with the data it was written from.
pub struct Source {
    pub bound: Bound,
    pub work: Revision,
    pub state: State,
    pub input: Input,
    /// Digest of the data file.
    pub input_sha256: String,
}

/// Opens a file for someone of the workspace and records that they did.
pub fn open(caller: &Caller, report: &str, kind: FileKind) -> Result<Copy> {
    let cases = caller.get::<Cases>();
    let file = caller.read(|tx| ready(tx, cases, report, kind))?;
    let bytes = read(&caller.app, &file)?;
    // The file was read outside a transaction, so access and version are checked again.
    caller.write(|tx| {
        if ready(tx, cases, report, kind)? != file {
            return Err(Error::conflict(
                "REPORT_ARTIFACT_CHANGED",
                "El informe cambió mientras se abría. Ábrelo de nuevo.",
            ));
        }
        super::opened(tx, report)
    })?;
    Ok(Copy { kind, sha256: file.artifact_hash.hex_digest, bytes })
}

fn ready(tx: &Tx, cases: &Cases, report: &str, kind: FileKind) -> Result<ReportFile> {
    let (state, _) = state(tx, cases, report)?;
    file(&state, kind)
}

/// Where a file of a finished report is.
pub fn file(state: &State, kind: FileKind) -> Result<ReportFile> {
    let file = state.file(kind).filter(|_| state.status.done()).ok_or_else(|| {
        Error::conflict("REPORT_ARTIFACT_NOT_READY", "Este informe todavía no tiene archivos.")
    })?;
    if file.object.size_bytes > kind.limit() {
        return Err(Error::unavailable(
            "REPORT_ARTIFACT_BOUND",
            "El archivo de este informe es más grande de lo que Traza puede mostrar.",
        ));
    }
    Ok(file.clone())
}

/// The bytes of a file, which must be the ones that were issued.
pub fn read(app: &App, file: &ReportFile) -> Result<Vec<u8>> {
    if file.artifact_hash != file.object.sha256 {
        return Err(Error::unavailable(
            "REPORT_ARTIFACT_INTEGRITY",
            "El registro de este archivo está dañado, así que no se muestra.",
        ));
    }
    Files::new(&app.cfg.data).open(&file.object)
}

/// The data of a finished report, tied to its exact version of the case.
pub fn source(
    tx: &Tx,
    app: &App,
    case: &str,
    report: &str,
    version: Option<i64>,
) -> Result<Source> {
    let cases = app.get::<Cases>();
    tx.require("report:read")?;
    let bound = bound(tx, report)?.filter(|bound| bound.case_id == case).ok_or_else(|| {
        Error::missing("REPORT_VIEW_NOT_FOUND", "Este caso no tiene ese informe.")
    })?;
    let work = cases.get(tx, case, Some(bound.revision))?;
    let (state, request) = state(tx, cases, report)?;
    if version.is_some_and(|version| version != state.version) {
        return Err(Error::conflict(
            "REPORT_VIEW_VERSION_CONFLICT",
            "El informe cambió. Ábrelo de nuevo.",
        ));
    }
    if !state.status.done() {
        return Err(Error::invalid("REPORT_VIEW_NOT_READY", "Este informe todavía no está listo."));
    }
    let asked = |name: &str| request.parameters.get(name).cloned().unwrap_or_default();
    if asked("case_id") != *work.case_id
        || asked("revision") != work.revision
        || asked("sha256") != *work.sha256
    {
        return Err(unbound());
    }
    let stored = file(&state, FileKind::Input)?;
    let input: Input = serde_json::from_slice(&read(app, &stored)?).map_err(|_| unbound())?;
    let same = input.report_id == report
        && input.template_code == request.template_code
        && input.template_version == request.template_version
        && input.binding("case_id") == Some(case)
        && input.revision() == work.revision
        && input.binding("sha256") == Some(work.sha256.as_str())
        && input.generated_at == work.updated_at;
    if !same {
        return Err(unbound());
    }
    Ok(Source { bound, work, state, input, input_sha256: stored.artifact_hash.hex_digest })
}

fn unbound() -> Error {
    Error::integrity(
        "REPORT_VIEW_BINDING_INVALID",
        "El archivo de datos no corresponde a la versión del caso que dice este informe.",
    )
}
