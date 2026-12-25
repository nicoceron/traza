//! Forms, and the requests that send them to other companies.

use serde::Deserialize;
use traza_kit::{Check, Limit, Page, Rule, Str, unchecked};
use traza_web::{Body, Caller, Created, Json, Key, Out, Path, Query, Routes};

use super::{AtVersion, GET, OfCase, POST, Versions};
use crate::{
    request::{self, CreateRequest, Issued, RequestView, Revoke},
    submission::Submission,
    template::{self, Content, Context, Publish, Requirements, SaveDraft, Template},
    work,
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .api(GET, "/v1/kyb/templates", "kyb.templates", templates)
        .api(POST, "/v1/kyb/templates", "kyb.template_create", create_template)
        .api(POST, "/v1/kyb/templates/preview", "kyb.template_preview", preview)
        .api(GET, "/v1/kyb/templates/{template_id}", "kyb.template", get_template)
        .api(GET, "/v1/kyb/templates/{template_id}/history", "kyb.template_history", versions)
        .api(POST, "/v1/kyb/templates/{template_id}/draft", "kyb.template_draft", draft)
        .api(POST, "/v1/kyb/templates/{template_id}/publish", "kyb.template_publish", publish)
        .api(GET, "/v1/kyb/requests", "kyb.requests", requests)
        .api(POST, "/v1/kyb/requests", "kyb.request_create", create_request)
        .api(GET, "/v1/kyb/requests/{request_id}", "kyb.request", get_request)
        .api(GET, "/v1/kyb/requests/{request_id}/submission", "kyb.submission", submission)
        .api(POST, "/v1/kyb/requests/{request_id}/revoke", "kyb.request_revoke", revoke)
}

const fn yes() -> bool {
    true
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Forms {
    #[serde(default = "yes")]
    published_only: bool,
    #[serde(default)]
    cursor: Str<0, 160>,
    #[serde(default)]
    limit: Limit<20, 50>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct OneForm {
    #[serde(default = "yes")]
    published_only: bool,
    #[serde(default)]
    revision: Option<i64>,
}
unchecked!(Forms, OneForm);

/// A form to try on the facts of a case, before anyone receives it.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Preview {
    content: Content,
    context: Context,
}

impl Check for Preview {
    fn check(&self) -> Result<(), Rule> {
        self.content.check()
    }
}

async fn templates(caller: Caller, Query(q): Query<Forms>) -> Out<Json<Page<Template>>> {
    Ok(Json(caller.read(|tx| template::list(tx, q.published_only, &q.cursor, *q.limit))?))
}

async fn create_template(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<Content>,
) -> Out<Created<Template>> {
    Ok(Created(caller.write(|tx| template::create(tx, &body, &key))?))
}

async fn preview(caller: Caller, Body(body): Body<Preview>) -> Out<Json<Requirements>> {
    caller.require("case:read")?;
    Ok(Json(body.content.applied_to(&body.context)))
}

async fn get_template(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<OneForm>,
) -> Out<Json<Template>> {
    Ok(Json(caller.read(|tx| template::get(tx, &id, q.revision, q.published_only))?))
}

async fn versions(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<Versions>,
) -> Out<Json<Page<Template>>> {
    Ok(Json(caller.read(|tx| template::history(tx, &id, q.before, *q.limit))?))
}

async fn draft(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<SaveDraft>,
) -> Out<Json<Template>> {
    Ok(Json(caller.write(|tx| template::draft(tx, &id, &body, &key))?))
}

async fn publish(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Publish>,
) -> Out<Json<Template>> {
    Ok(Json(caller.write(|tx| template::publish(tx, &id, &body, &key))?))
}

async fn requests(caller: Caller, Query(q): Query<OfCase>) -> Out<Json<Page<RequestView>>> {
    Ok(Json(caller.read(|tx| request::list(tx, &q.case_id, &q.cursor, *q.limit))?))
}

async fn create_request(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<CreateRequest>,
) -> Out<Created<Issued>> {
    Ok(Created(caller.write(|tx| request::create(tx, &caller, &body, &key))?))
}

async fn get_request(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<AtVersion>,
) -> Out<Json<RequestView>> {
    Ok(Json(caller.read(|tx| request::get(tx, &id, q.revision))?))
}

async fn submission(caller: Caller, Path(id): Path<String>) -> Out<Json<Submission>> {
    Ok(Json(caller.read(|tx| request::submission(tx, &id))?))
}

async fn revoke(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Revoke>,
) -> Out<Json<RequestView>> {
    let view = caller.write(|tx| request::revoke(tx, &id, &body, &key))?;
    work::sweep(&caller.app);
    Ok(Json(view))
}
