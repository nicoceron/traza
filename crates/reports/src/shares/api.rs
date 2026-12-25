//! The JSON contract of shared links: four operations for the workspace and four for whoever
//! holds a link.

use http::{HeaderMap, HeaderValue, Method, header};
use serde::{Deserialize, Serialize};
use traza_kit::{Check, Error, Limit, Result, Rule, rule, unchecked};
use traza_web::{
    Body, Caller, Created as Answer, Json, Key, Out, Path, Query, Response, Routes,
    axum::response::IntoResponse,
};

use super::{
    Created, Kind, NewShare, Share, Withdraw,
    guest::{self, Session},
    visitor::{Visitor, forget, remember},
};
use crate::issued::api::download;

const GET: Method = Method::GET;
const POST: Method = Method::POST;

pub fn routes() -> Routes {
    Routes::new()
        .api(GET, "/v1/lifecycle/cases/{case_id}/shares", "lifecycle.shares", list)
        .api(POST, "/v1/lifecycle/cases/{case_id}/shares", "lifecycle.share_create", create)
        .api(GET, "/v1/lifecycle/shares/{share_id}", "lifecycle.share_get", get)
        .api(POST, "/v1/lifecycle/shares/{share_id}/revoke", "lifecycle.share_revoke", revoke)
        .api(POST, "/v1/shared/exchange", "shared.exchange", exchange)
        .api(GET, "/v1/shared/session", "shared.session", session)
        .api(GET, "/v1/shared/artifacts/{kind}", "shared.artifact", artifact)
        .api(POST, "/v1/shared/close", "shared.close", close)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Window {
    #[serde(default)]
    limit: Limit<50, 100>,
    #[serde(default)]
    offset: i64,
}

impl Check for Window {
    fn check(&self) -> Result<(), Rule> {
        rule!((0..=100_000).contains(&self.offset), "SHARE_OFFSET_INVALID", "offset");
        Ok(())
    }
}

async fn list(
    caller: Caller,
    Path(case): Path<String>,
    Query(window): Query<Window>,
) -> Out<Json<Vec<Share>>> {
    Ok(Json(caller.read(|tx| super::list(tx, &case, *window.limit, window.offset))?))
}

async fn create(
    caller: Caller,
    Path(case): Path<String>,
    Key(key): Key,
    Body(body): Body<NewShare>,
) -> Out<Answer<Created>> {
    let cases = caller.get();
    Ok(Answer(caller.write(|tx| super::create(tx, cases, &case, &body, &key))?))
}

async fn get(caller: Caller, Path(share): Path<String>) -> Out<Json<Share>> {
    Ok(Json(caller.read(|tx| super::get(tx, &share))?))
}

async fn revoke(
    caller: Caller,
    Path(share): Path<String>,
    Key(key): Key,
    Body(body): Body<Withdraw>,
) -> Out<Json<Share>> {
    Ok(Json(caller.write(|tx| super::withdraw(tx, &share, &body, &key))?))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Exchange {
    token: String,
}
unchecked!(Exchange);

async fn exchange(visitor: Visitor, Body(body): Body<Exchange>) -> Out<Response> {
    let app = &visitor.app;
    let (view, session) = guest::exchange(app, &visitor.who, &body.token, visitor.previous())?;
    Ok(remember(app, Json(view), &session)?)
}

async fn session(visitor: Visitor) -> Out<Response> {
    let session = visitor.session()?;
    let (app, who) = (&visitor.app, &visitor.who);
    let view = app.db.read(who, |tx| Ok(guest::Visit::enter(tx, session)?.view()))?;
    Ok(match guest::renew(app, who, session)? {
        Some(until) => remember(app, Json(view), &Session { token: session.into(), until })?,
        None => Json(view).into_response(),
    })
}

async fn artifact(visitor: Visitor, headers: HeaderMap, Path(kind): Path<String>) -> Out<Response> {
    let session = visitor.session()?;
    let kind = Kind::parse(&kind)
        .ok_or_else(|| Error::validation(Some("kind".into()), "SHARE_KIND_INVALID"))?;
    let copy = guest::open(&visitor.app, &visitor.who, session, kind)?;
    Ok(sealed(download(copy, &format!("shared-report.{kind}"), &headers)))
}

/// A file that leaves the workspace runs nothing and tells nobody where it came from.
pub(crate) fn sealed(mut response: Response) -> Response {
    let headers = response.headers_mut();
    headers.insert(header::REFERRER_POLICY, HeaderValue::from_static("no-referrer"));
    headers.insert(
        header::CONTENT_SECURITY_POLICY,
        HeaderValue::from_static(
            "sandbox; default-src 'none'; style-src 'unsafe-inline'; font-src data:",
        ),
    );
    response
}

#[derive(Serialize)]
struct Closed {
    closed: bool,
}

async fn close(visitor: Visitor) -> Out<Response> {
    if let Some(session) = visitor.previous() {
        visitor.app.db.write(&visitor.who, |tx| guest::close(tx, session))?;
    }
    Ok(forget(&visitor.app, Json(Closed { closed: true }))?)
}
