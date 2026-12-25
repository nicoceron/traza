//! The JSON contract of removing reports.

use http::Method;
use serde::{Deserialize, Serialize};
use traza_cases::{ident, lifecycle};
use traza_db::Tx;
use traza_kit::{Digest, Identifier, Limit, Result, Str, unchecked};
use traza_web::{Body, Caller, Json, Key, Out, Path, Query, Routes};

use super::{Plan, Progress, Removal, Retire, operation, resume, retire, reviewed, status};

const GET: Method = Method::GET;
const POST: Method = Method::POST;

pub fn routes() -> Routes {
    Routes::new()
        .api(GET, "/v1/lifecycle/cases/{case_id}/reports", "report_retention.reports", reports)
        .api(GET, "/v1/lifecycle/reports/{report_id}/retention-plan", "report_retention.plan", plan)
        .api(POST, "/v1/lifecycle/reports/{report_id}/retire", "report_retention.retire", order)
        .api(
            GET,
            "/v1/lifecycle/report-operations/{operation_key}",
            "report_retention.operation",
            ordered,
        )
        .api(
            GET,
            "/v1/lifecycle/report-removals/{admission_sha256}",
            "report_retention.status",
            progress,
        )
        .api(
            POST,
            "/v1/lifecycle/report-removals/{admission_sha256}/resume",
            "report_retention.resume",
            again,
        )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Window {
    #[serde(default)]
    after: Str<0, 160>,
    #[serde(default)]
    limit: Limit<20, 50>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Command {
    request_sha256: Digest,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Resume {}
unchecked!(Window, Command, Resume);

/// A report of a case, whether it still has files or not.
#[derive(Serialize)]
struct Candidate {
    report_id: String,
    report_version: i64,
    case_revision: i64,
    template_code: String,
    status: String,
    removal_sha256: Option<String>,
}

#[derive(Serialize)]
struct Candidates {
    tenant_id: Identifier,
    case_id: Identifier,
    items: Vec<Candidate>,
    next_cursor: Option<String>,
}

/// Reports of a case in the order of their identifiers, also when nobody may open the case.
fn candidates(tx: &Tx, case: &str, window: &Window) -> Result<Candidates> {
    lifecycle::get(tx, case)?;
    let mut items = tx.all(
        "SELECT r.report_id, r.version, w.revision, r.payload_json ->> '$.template_code',
            r.status, m.admission_sha256
         FROM reports_report_request r
         JOIN work_report w ON w.report_id = r.report_id AND w.tenant_id = r.tenant_id
         LEFT JOIN report_removal_member m ON m.report_id = r.report_id
         WHERE w.tenant_id = ? AND w.case_id = ? AND r.report_id > ?
         ORDER BY r.report_id LIMIT ?",
        (tx.tenant()?, case, &*window.after, *window.limit as i64 + 1),
        |row| {
            Ok(Candidate {
                report_id: row.get(0)?,
                report_version: row.get(1)?,
                case_revision: row.get(2)?,
                template_code: row.get(3)?,
                status: row.get(4)?,
                removal_sha256: row.get(5)?,
            })
        },
    )?;
    let more = items.len() > *window.limit;
    items.truncate(*window.limit);
    let next_cursor = items.last().filter(|_| more).map(|last| last.report_id.clone());
    Ok(Candidates { tenant_id: ident(tx.tenant()?)?, case_id: ident(case)?, items, next_cursor })
}

async fn reports(
    caller: Caller,
    Path(case): Path<String>,
    Query(window): Query<Window>,
) -> Out<Json<Candidates>> {
    Ok(Json(caller.read(|tx| candidates(tx, &case, &window))?))
}

async fn plan(caller: Caller, Path(report): Path<String>) -> Out<Json<Plan>> {
    Ok(Json(reviewed(&caller, &report)?))
}

/// The answer is the order. Its files are erased when someone asks to go on, or by Traza a
/// moment later.
async fn order(
    caller: Caller,
    Path(report): Path<Identifier>,
    Key(key): Key,
    Body(body): Body<Retire>,
) -> Out<Json<Option<Removal>>> {
    Ok(Json(retire(&caller, &[(report, body, key)])?.pop()))
}

async fn ordered(
    caller: Caller,
    Path(key): Path<String>,
    Query(command): Query<Command>,
) -> Out<Json<Removal>> {
    Ok(Json(caller.read(|tx| operation(tx, &key, &command.request_sha256))?))
}

async fn progress(caller: Caller, Path(removal): Path<String>) -> Out<Json<Progress>> {
    Ok(Json(caller.read(|tx| status(tx, &removal))?))
}

async fn again(
    caller: Caller,
    Path(removal): Path<String>,
    Key(_): Key,
    Body(_): Body<Resume>,
) -> Out<Json<Progress>> {
    Ok(Json(resume(&caller.app, &caller.actor, &removal).await?))
}
