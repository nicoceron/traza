//! The JSON contract of help and of reports about evidence.

use http::Method;
use serde::Deserialize;
use traza_cases::Cases;
use traza_kit::{Digest, Error, Limit, Page, Result, Str, unchecked};
use traza_source::impact::{self, Affected, Work};
use traza_web::{Body, Caller, Created, Json, Key, Out, Path, Query, Routes};

use crate::{
    acting::Acting,
    failure::{self, Failed},
    feedback::{self, Report},
    status::{self, Status},
    support::{self, Request},
};

const GET: Method = Method::GET;
const POST: Method = Method::POST;

pub fn routes() -> Routes {
    const REQUESTS: &str = "/v1/support/requests";
    const REQUEST: &str = "/v1/support/requests/{request_id}";
    const REPORTS: &str = "/v1/feedback";
    const REPORT: &str = "/v1/feedback/{feedback_id}";
    Routes::new()
        .api(GET, "/v1/support/status", "support.status", service)
        .api(GET, "/v1/support/failures", "support.failures", failures)
        .api(GET, "/v1/support/affected-work", "support.affected_work", affected)
        .api(GET, REQUESTS, "support.requests.list", requests)
        .api(POST, REQUESTS, "support.requests.submit", submit)
        .api(GET, REQUEST, "support.requests.get", request)
        .api(GET, &format!("{REQUEST}/history"), "support.requests.history", messages)
        .api(POST, &format!("{REQUEST}/respond"), "support.requests.respond", respond)
        .api(POST, &format!("{REQUEST}/inform"), "support.requests.inform", inform)
        .api(GET, "/v1/support-operations/{key}", "support.operation", asked)
        .api(GET, REPORTS, "feedback.list", reports)
        .api(POST, REPORTS, "feedback.submit", report)
        .api(GET, REPORT, "feedback.get", reported)
        .api(GET, &format!("{REPORT}/history"), "feedback.history", decisions)
        .api(POST, &format!("{REPORT}/triage"), "feedback.triage", triage)
        .api(GET, "/v1/feedback-operations/{key}", "feedback.operation", done)
}

/// Digest of the request a caller wants to reconcile.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    request_sha256: Digest,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AtRevision {
    #[serde(default)]
    revision: Option<i64>,
}

/// Versions of one record, newest first.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Before {
    #[serde(default)]
    before: Option<i64>,
    #[serde(default)]
    limit: Limit<20, 50>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct FailureQuery {
    #[serde(default)]
    cursor: Option<Str<1, 600>>,
    #[serde(default)]
    limit: Limit<20, 50>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct WorkQuery {
    capability_id: Str<3, 80>,
    kind: Work,
    #[serde(default)]
    cursor: Option<Str<1, 600>>,
    #[serde(default)]
    limit: Limit<20, 50>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RequestQuery {
    #[serde(default)]
    cursor: Str<0, 200>,
    #[serde(default)]
    limit: Limit<20, 50>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ReportQuery {
    case_id: Str<1, 160>,
    #[serde(default)]
    cursor: Str<0, 160>,
    #[serde(default)]
    limit: Limit<20, 50>,
}
unchecked!(Asked, AtRevision, Before, FailureQuery, WorkQuery, RequestQuery, ReportQuery);

/// Versions start at one.
fn version(number: Option<i64>, code: &'static str) -> Result<Option<i64>> {
    if number.is_some_and(|number| number < 1) {
        return Err(Error::invalid(code, "Esa versión no existe."));
    }
    Ok(number)
}

async fn service(caller: Caller) -> Out<Json<Status>> {
    Ok(Json(caller.read(|tx| status::status(tx, &caller.app))?))
}

async fn failures(caller: Caller, Query(q): Query<FailureQuery>) -> Out<Json<Page<Failed>>> {
    let cursor = q.cursor.as_deref();
    Ok(Json(caller.read(|tx| failure::list(&Acting::own(tx)?, cursor, *q.limit))?))
}

async fn affected(caller: Caller, Query(q): Query<WorkQuery>) -> Out<Json<Page<Affected>>> {
    let cursor = q.cursor.as_deref();
    Ok(Json(caller.read(|tx| impact::affected(tx, &q.capability_id, q.kind, cursor, *q.limit))?))
}

async fn requests(caller: Caller, Query(q): Query<RequestQuery>) -> Out<Json<Page<Request>>> {
    Ok(Json(caller.read(|tx| support::list(&Acting::own(tx)?, Some(&q.cursor), *q.limit))?))
}

async fn submit(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<support::Submit>,
) -> Out<Created<Request>> {
    let cases = caller.get::<Cases>();
    Ok(Created(caller.write(|tx| support::submit(&Acting::own(tx)?, cases, &body, &key))?))
}

async fn request(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<AtRevision>,
) -> Out<Json<Request>> {
    let revision = version(q.revision, "SUPPORT_PAGE_INVALID")?;
    Ok(Json(caller.read(|tx| support::get(&Acting::own(tx)?, &id, revision))?))
}

async fn messages(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<Before>,
) -> Out<Json<Page<Request>>> {
    let before = version(q.before, "SUPPORT_PAGE_INVALID")?;
    Ok(Json(caller.read(|tx| support::history(&Acting::own(tx)?, &id, before, *q.limit))?))
}

async fn respond(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<support::Respond>,
) -> Out<Json<Request>> {
    Ok(Json(caller.write(|tx| support::respond(&Acting::own(tx)?, &id, &body, &key))?))
}

async fn inform(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<support::Inform>,
) -> Out<Json<Request>> {
    Ok(Json(caller.write(|tx| support::inform(&Acting::own(tx)?, &id, &body, &key))?))
}

async fn asked(
    caller: Caller,
    Path(key): Path<String>,
    Query(q): Query<Asked>,
) -> Out<Json<Request>> {
    let done = caller.read(|tx| support::operation(&Acting::own(tx)?, &key, &q.request_sha256))?;
    Ok(Json(done.ok_or_else(|| {
        Error::missing("SUPPORT_OPERATION_NOT_FOUND", "Esa solicitud no se llegó a guardar.")
    })?))
}

async fn reports(caller: Caller, Query(q): Query<ReportQuery>) -> Out<Json<Page<Report>>> {
    let cases = caller.get::<Cases>();
    let list = |tx: &traza_db::Tx| feedback::list(tx, cases, &q.case_id, Some(&q.cursor), *q.limit);
    Ok(Json(caller.read(list)?))
}

async fn report(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<feedback::Submit>,
) -> Out<Created<Report>> {
    let cases = caller.get::<Cases>();
    Ok(Created(caller.write(|tx| feedback::submit(tx, cases, &body, &key))?))
}

async fn reported(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<AtRevision>,
) -> Out<Json<Report>> {
    let revision = version(q.revision, "FEEDBACK_PAGE_INVALID")?;
    let cases = caller.get::<Cases>();
    Ok(Json(caller.read(|tx| feedback::get(tx, cases, &id, revision))?))
}

async fn decisions(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<Before>,
) -> Out<Json<Page<Report>>> {
    let before = version(q.before, "FEEDBACK_PAGE_INVALID")?;
    let cases = caller.get::<Cases>();
    Ok(Json(caller.read(|tx| feedback::history(tx, cases, &id, before, *q.limit))?))
}

async fn triage(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<feedback::Triage>,
) -> Out<Json<Report>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.write(|tx| feedback::triage(tx, cases, &id, &body, &key))?))
}

async fn done(
    caller: Caller,
    Path(key): Path<String>,
    Query(q): Query<Asked>,
) -> Out<Json<Report>> {
    let cases = caller.get::<Cases>();
    let done = caller.read(|tx| feedback::operation(tx, cases, &key, &q.request_sha256))?;
    Ok(Json(done.ok_or_else(|| {
        Error::missing("FEEDBACK_OPERATION_NOT_FOUND", "Ese reporte no se llegó a guardar.")
    })?))
}
