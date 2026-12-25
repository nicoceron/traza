//! The JSON contract of reports.

use http::{HeaderMap, HeaderValue, Method, StatusCode, header};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use traza_cases::Cases;
use traza_kit::{Check, Error, Result, Rule, Str, rule, sha256};
use traza_web::{
    Accepted, Body, Caller, Json, Key, Out, Path, Response, Routes, axum::response::IntoResponse,
};

use super::{CaseReport, Copy, FileKind, Listed, Request, State, state};

const GET: Method = Method::GET;
const POST: Method = Method::POST;

pub fn routes() -> Routes {
    Routes::new()
        .api(GET, "/v1/workflows/{case_id}/reports", "workflows.reports.list", list)
        .api(POST, "/v1/workflows/{case_id}/reports", "workflows.reports.create", ask)
        .api(GET, "/v1/workflows/{case_id}/reports/{report_id}", "workflows.report", one)
        .api(
            POST,
            "/v1/workflows/{case_id}/reports/{report_id}/execute",
            "workflows.reports.execute",
            execute,
        )
        .api(POST, "/v1/reports", "reports.create", create)
        .api(GET, "/v1/reports/{report_id}", "reports.get", get)
        .api(GET, "/v1/reports/{report_id}/artifacts/{artifact_kind}", "reports.artifact", artifact)
}

#[derive(Serialize)]
struct Reports {
    items: Vec<Listed>,
}

async fn list(caller: Caller, Path(case): Path<String>) -> Out<Json<Reports>> {
    Ok(Json(Reports { items: caller.read(|tx| super::list(tx, caller.get(), &case))? }))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Issue {
    expected_revision: i64,
}
impl Check for Issue {
    fn check(&self) -> Result<(), Rule> {
        rule!(self.expected_revision >= 1, "REVISION_INVALID", "expected_revision");
        Ok(())
    }
}

async fn ask(
    caller: Caller,
    Path(case): Path<String>,
    Key(key): Key,
    Body(body): Body<Issue>,
) -> Out<Accepted<State>> {
    let cases = caller.get::<Cases>();
    let state = caller.write(|tx| super::ask(tx, cases, &case, body.expected_revision, &key))?;
    Ok(Accepted(state))
}

async fn one(
    caller: Caller,
    Path((case, report)): Path<(String, String)>,
) -> Out<Json<CaseReport>> {
    Ok(Json(caller.read(|tx| super::get(tx, caller.get(), &case, &report))?))
}

async fn execute(
    caller: Caller,
    Path((case, report)): Path<(String, String)>,
    Key(_): Key,
) -> Out<Json<State>> {
    caller.require("report:create")?;
    caller.read(|tx| super::get(tx, caller.get(), &case, &report))?;
    Ok(Json(super::run(&caller.app, &caller.actor, &report).await?))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Create {
    template_code: Str<1, 160>,
    template_version: i64,
    #[serde(default = "spanish")]
    locale: Str<2, 35>,
    #[serde(default)]
    parameters: Map<String, Value>,
}

fn spanish() -> Str<2, 35> {
    Str::clip("es-CO")
}

impl Check for Create {
    fn check(&self) -> Result<(), Rule> {
        rule!(self.template_version >= 1, "TEMPLATE_VERSION_INVALID", "template_version");
        Ok(())
    }
}

/// A report that belongs to no case. No template of this kind exists today, so it ends saying
/// so.
async fn create(caller: Caller, Key(key): Key, Body(body): Body<Create>) -> Out<Accepted<State>> {
    let state = caller.write(|tx| {
        tx.require("report:create")?;
        let id = format!("report-{}", &sha256(format!("{}\0{}", tx.tenant()?, key.as_str()))[..32]);
        let (template, version) = (&body.template_code, body.template_version);
        let parameters = Value::Object(body.parameters);
        let request = Request::new(tx, &id, template, version, &body.locale, parameters)?;
        state::create(tx, &request, &key)
    })?;
    Ok(Accepted(state))
}

async fn get(caller: Caller, Path(report): Path<String>) -> Out<Json<State>> {
    Ok(Json(caller.read(|tx| super::state(tx, caller.get(), &report))?.0))
}

async fn artifact(
    caller: Caller,
    headers: HeaderMap,
    Path((report, kind)): Path<(String, String)>,
) -> Out<Response> {
    let kind = FileKind::parse(&kind).ok_or_else(|| {
        Error::validation(Some("artifact_kind".into()), "REPORT_ARTIFACT_KIND_INVALID")
    })?;
    let copy = super::open(&caller, &report, kind)?;
    let name = format!("{report}-{}", kind.as_str());
    Ok(download(copy, &name, &headers))
}

/// Sends a file as a download, or says that the caller already has it.
pub fn download(copy: Copy, name: &str, headers: &HeaderMap) -> Response {
    let tag = format!("\"{}\"", copy.sha256);
    let known = headers.get(header::IF_NONE_MATCH).is_some_and(|sent| sent == tag.as_str());
    let place = format!("attachment; filename=\"{name}\"");
    let headers = [
        (header::ETAG, text(&tag)),
        (header::CACHE_CONTROL, text("no-store, private")),
        (header::CONTENT_DISPOSITION, text(&place)),
        (header::CONTENT_TYPE, text(copy.kind.media())),
        (header::X_CONTENT_TYPE_OPTIONS, text("nosniff")),
    ];
    if known {
        (StatusCode::NOT_MODIFIED, headers).into_response()
    } else {
        (headers, copy.bytes).into_response()
    }
}

fn text(value: &str) -> HeaderValue {
    HeaderValue::from_str(value).unwrap_or(HeaderValue::from_static("attachment"))
}
