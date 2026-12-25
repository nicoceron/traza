//! Prepares a report. The work survives a restart: whoever takes over finds the request and
//! the files already kept, and ends with the same report.

use chrono::TimeDelta;
use traza_cases::{Cases, work::Revision};
use traza_db::{Actor, Names, Pepper, Tx};
use traza_kit::{At, Error, Kind, Result, canonical};
use traza_web::{App, Shared};

use super::{
    Bound, COVERED, FileKind, ReportFile, ReportResult, Request, State, Status, available, bound,
    input, issuer, parameters, state,
};
use crate::{
    covered::{self, Order},
    files::Files,
    paper::{self, Frame, html, pdf},
};

/// Minutes someone keeps the work before another may take it.
const LEASE: i64 = 2;
/// Unfinished reports looked at in each turn.
const TURN: i64 = 20;

/// A report that is ready to be written.
struct Work {
    report: String,
    token: String,
    bound: Bound,
    version: Revision,
    /// What the copy leaves visible, when it is a covered copy.
    order: Option<Order>,
    names: Names,
    issuer: String,
    by: String,
}

enum Turn {
    /// Someone else is at it, or there is nothing left to do.
    Settled(Box<State>),
    Mine(Box<Work>),
}

/// Prepares a report now, as the person who asked for it. When it is already finished, or
/// someone is preparing it, answers how it stands.
pub async fn run(app: &Shared, actor: &Actor, report: &str) -> Result<State> {
    let work = match app.db.write(actor, |tx| take(tx, app, report))? {
        Turn::Settled(state) => return Ok(*state),
        Turn::Mine(work) => *work,
    };
    let token = work.token.clone();
    let (shared, whose) = (app.clone(), actor.clone());
    let written = tokio::task::spawn_blocking(move || write(&shared, &whose, &work)).await;
    let written = written.map_err(Error::internal).and_then(|result| result);
    let (state, stray) = app.db.write(actor, |tx| {
        let state = match written {
            Ok(Some(result)) if held(tx, report, &token)? => state::complete(tx, result)?,
            // It took so long that someone else took over. Their answer is the one that counts.
            Ok(_) => return Ok((state::load(tx, report)?.0, available(tx, report).is_err())),
            Err(error) => state::fail(tx, report, reason(&error))?,
        };
        tx.run(
            "DELETE FROM work_report_lease WHERE report_id = ? AND execution_token = ?",
            (report, &token),
        )?;
        let failed = state.status == Status::Failed;
        Ok((state, failed))
    })?;
    if stray {
        // A report that failed or was removed leaves nothing on disk.
        Files::new(&app.cfg.data).sweep(report, &[])?;
    }
    Ok(state)
}

/// What a person can do something about keeps its name. The rest was already logged.
fn reason(error: &Error) -> &str {
    match error.kind() {
        Kind::Internal => {
            tracing::error!(%error, "report could not be prepared");
            "CASE_REPORT_EXECUTION_FAILED"
        }
        _ => error.code(),
    }
}

fn take(tx: &Tx, app: &App, report: &str) -> Result<Turn> {
    tx.require("report:create")?;
    let cases = app.get::<Cases>();
    let (state, request) = super::state(tx, cases, report)?;
    let bound = bound(tx, report)?.ok_or_else(|| {
        Error::missing("WORK_REPORT_NOT_FOUND", "Este informe no pertenece a ningún caso.")
    })?;
    if state.status.settled() || state.status == Status::Draft {
        return Ok(Turn::Settled(Box::new(state)));
    }
    if state.requested_by != tx.principal_id()? {
        return Err(Error::policy(
            "REPORT_REQUESTER_REQUIRED",
            "Este informe lo termina quien lo pidió.",
        ));
    }
    let token = Pepper::token();
    let until = At::new(*tx.now() + TimeDelta::minutes(LEASE));
    let taken = tx.run(
        "INSERT INTO work_report_lease (report_id, tenant_id, execution_token, expires_at)
         VALUES (?1, ?2, ?3, ?4)
         ON CONFLICT(report_id) DO UPDATE SET execution_token = ?3, expires_at = ?4
         WHERE expires_at <= ?5",
        (report, tx.tenant()?, &token, until, tx.now()),
    )?;
    if taken == 0 {
        return Ok(Turn::Settled(Box::new(state)));
    }
    state::start(tx, report, &format!("case-report-{report}"))?;
    let version = cases.get(tx, &bound.case_id, Some(bound.revision))?;
    let order = order(tx, app, &request, &version)?;
    Ok(Turn::Mine(Box::new(Work {
        report: report.into(),
        token,
        bound,
        version,
        order,
        names: tx.names()?,
        issuer: issuer(tx, &request.requested_by)?,
        by: tx.name_of(&request.requested_by)?,
    })))
}

/// What has to be written, checked against the exact version that was asked for.
fn order(tx: &Tx, app: &App, request: &Request, work: &Revision) -> Result<Option<Order>> {
    let mut expected = parameters(work);
    let order = match (request.template_code.as_str(), request.template_version) {
        (super::CASE, 1) => None,
        (COVERED, 1) => {
            let order = covered::order(tx, app, &request.report_id)?;
            expected["derivative_sha256"] = order.receipt.sha256.as_str().into();
            Some(order)
        }
        _ => {
            return Err(Error::integrity(
                "CASE_REPORT_TEMPLATE_INVALID",
                "Traza no conoce el formato en que se pidió este informe.",
            ));
        }
    };
    if request.parameters != expected {
        return Err(Error::integrity(
            "CASE_REPORT_BINDING_INVALID",
            "El informe pedido no corresponde a la versión guardada del caso.",
        ));
    }
    Ok(order)
}

fn held(tx: &Tx, report: &str, token: &str) -> Result<bool> {
    tx.exists(
        "SELECT 1 FROM work_report_lease WHERE report_id = ? AND execution_token = ?",
        (report, token),
    )
}

/// Writes the four files. Doing it again gives the same bytes. `None` when it took so long that
/// the work is no longer ours.
fn write(app: &App, actor: &Actor, work: &Work) -> Result<Option<ReportResult>> {
    let cases = app.get::<Cases>();
    let input = match &work.order {
        None => input::compose(cases, &work.version, &work.report)?,
        Some(order) => covered::input(order)?,
    };
    let frame = Frame {
        cases,
        names: &work.names,
        workspace: &work.issuer,
        issued: Some((work.bound.requested_at, &work.by)),
    };
    let paper = paper::compose(&input, &frame)?;
    let contents = [
        (FileKind::Input, canonical(&input).into_bytes()),
        (FileKind::Evidence, canonical(&input.supports()).into_bytes()),
        (FileKind::Html, html::file(&paper).into_bytes()),
        (FileKind::Pdf, pdf::set(&paper, &work.report, work.bound.requested_at)?),
    ];
    if contents.iter().any(|(kind, bytes)| bytes.len() as u64 > kind.limit()) {
        return Err(Error::too_large(
            "REPORT_ARTIFACT_BOUND",
            "El caso tiene más evidencia de la que cabe en un informe. Quita la que no uses.",
        ));
    }
    if !app.db.read(actor, |tx| held(tx, &work.report, &work.token))? {
        return Ok(None);
    }
    let store = Files::new(&app.cfg.data);
    let mut artifacts = Vec::new();
    for (kind, bytes) in &contents {
        let object = store.put(&work.report, kind.as_str(), kind.media(), bytes)?;
        artifacts.push(ReportFile { kind: *kind, artifact_hash: object.sha256.clone(), object });
    }
    let kept: Vec<_> = artifacts.iter().map(|file| file.object.clone()).collect();
    store.sweep(&work.report, &kept)?;
    Ok(Some(ReportResult {
        report_id: work.report.clone(),
        status: Status::Ready,
        input_hash: artifacts[0].artifact_hash.clone(),
        artifacts,
        warnings: input.caveats,
        completed_at: At::now(),
    }))
}

/// Ends what a restart left halfway, and tells apart the requests that nobody can prepare.
pub async fn finish(app: Shared) -> Result<()> {
    let system = Actor::system("reports");
    let limit = At::new(*At::now() - TimeDelta::minutes(LEASE));
    let left = app.db.read(&system, |tx| {
        tx.all(
            "SELECT r.report_id, r.tenant_id, r.requested_by, w.report_id IS NOT NULL
             FROM reports_report_request r
             LEFT JOIN work_report w ON w.report_id = r.report_id
             LEFT JOIN work_report_lease l ON l.report_id = r.report_id
             WHERE r.status IN ('pending', 'running') AND r.updated_at <= ?1
               AND COALESCE(l.expires_at, '') <= ?2
             ORDER BY r.updated_at LIMIT ?3",
            (limit, tx.now(), TURN),
            |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, String>(2)?,
                    row.get::<_, bool>(3)?,
                ))
            },
        )
    })?;
    for (report, tenant, by, of_case) in left {
        let actor = Actor::person(&by, Some(&tenant), &system.trace);
        let failed = if of_case {
            run(&app, &actor, &report).await.err()
        } else {
            // Only the reports of a case have a template. The earlier application answered the
            // others with this same code when it tried to prepare them.
            Some(Error::missing("REPORT_TEMPLATE_NOT_FOUND", "Traza no conoce ese informe."))
        };
        if let Some(error) = failed {
            app.db.write(&system, |tx| {
                state::fail(&tx.as_system(&tenant)?, &report, reason(&error))
            })?;
            Files::new(&app.cfg.data).sweep(&report, &[])?;
        }
    }
    Ok(())
}
