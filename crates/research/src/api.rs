//! The JSON contract of investigations, of the questions in SQL and of the search.

use http::Method;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use traza_cases::Cases;
use traza_kit::{Check, Digest, Identifier, Limit, Page, Rule, Str, rule, unchecked};
use traza_web::{Body, Caller, Created, Json, Key, Out, Path, Query, Routes};

use crate::{
    attach::{self, Attach, Kept, Receipt},
    capability::{self, Context},
    observe::Observation,
    plan::{self, Input, Preview},
    query,
    run::{self, Command, Run, Start, turn, work},
    search,
    store::{self, Approve, Investigation, Listed, Operation, READ, RUN, Revise},
    summary::{self, Summary},
};

const GET: Method = Method::GET;
const POST: Method = Method::POST;

pub fn routes() -> Routes {
    const ONE: &str = "/v1/investigations/{investigation_id}";
    const OF: &str = "/v1/investigation-runs/{run_id}";
    let below = |base: &str, rest: &str| format!("{base}/{rest}");
    Routes::new()
        .api(GET, "/v1/investigation-capabilities", "investigations.capabilities", capabilities)
        .api(POST, "/v1/investigations/preview", "investigations.preview", preview)
        .api(POST, "/v1/investigations", "investigations.create", create)
        .api(GET, "/v1/investigations", "investigations.list", list)
        .api(GET, ONE, "investigations.get", get)
        .api(POST, &below(ONE, "plans"), "investigations.revise", revise)
        .api(POST, &below(ONE, "runs"), "investigations.start", start)
        .api(GET, OF, "investigations.run", one)
        .api(GET, &below(OF, "observations"), "investigations.observations", observations)
        .api(GET, &below(OF, "summary"), "investigations.summary", summed)
        .api(GET, &below(OF, "attachments"), "investigations.attachments", attachments)
        .api(POST, &below(OF, "attachments"), "investigations.attach", attached)
        .api(POST, &below(OF, "cancel"), "investigations.cancel", cancel)
        .api(POST, &below(OF, "resume"), "investigations.resume", resume)
        .api(POST, &below(OF, "execute"), "investigations.execute", execute)
        .api(POST, "/v1/query", "query.execute", question)
        .api(GET, "/v1/search/documents", "search.documents", documents)
        .api(
            GET,
            "/v1/investigation-operations/{operation_key}",
            "investigations.operation",
            operation,
        )
}

impl Check for Approve {
    fn check(&self) -> Result<(), Rule> {
        self.input.check()
    }
}

impl Check for Revise {
    fn check(&self) -> Result<(), Rule> {
        rule!(self.expected_version >= 1, "VERSION_INVALID", "expected_version");
        self.input.check()
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Listing {
    #[serde(default)]
    cursor: Str<0, 400>,
    #[serde(default)]
    limit: Limit<20, 50>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Version {
    #[serde(default)]
    version: Option<i64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Part {
    #[serde(default)]
    step_id: Option<Identifier>,
    #[serde(default)]
    cursor: Str<0, 40>,
    #[serde(default)]
    limit: Limit<100, 100>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    request_sha256: Digest,
}

unchecked!(Listing, Version, Part, Asked, Start, Command);

async fn capabilities(caller: Caller) -> Out<Json<Value>> {
    caller.require(READ)?;
    Ok(Json(capability::catalog(&Context::now(&caller))))
}

async fn preview(caller: Caller, Body(input): Body<Input>) -> Out<Json<Preview>> {
    caller.require(READ)?;
    Ok(Json(plan::compile(&input, &Context::now(&caller))?))
}

async fn create(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<Approve>,
) -> Out<Created<Investigation>> {
    let context = Context::now(&caller);
    Ok(Created(caller.write(|tx| store::create(tx, &key, &body, &context))?))
}

async fn list(caller: Caller, Query(query): Query<Listing>) -> Out<Json<Page<Listed>>> {
    Ok(Json(caller.read(|tx| store::list(tx, Some(&query.cursor), *query.limit))?))
}

async fn get(
    caller: Caller,
    Path(id): Path<String>,
    Query(query): Query<Version>,
) -> Out<Json<Investigation>> {
    Ok(Json(caller.read(|tx| store::get(tx, &id, query.version))?))
}

async fn revise(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Revise>,
) -> Out<Json<Investigation>> {
    let context = Context::now(&caller);
    Ok(Json(caller.write(|tx| store::revise(tx, &key, &id, &body, &context))?))
}

async fn start(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Start>,
) -> Out<Created<Run>> {
    Ok(Created(caller.write(|tx| run::start(tx, &key, &id, &body))?))
}

async fn one(caller: Caller, Path(id): Path<String>) -> Out<Json<Run>> {
    Ok(Json(caller.read(|tx| run::get(tx, &id))?))
}

async fn observations(
    caller: Caller,
    Path(id): Path<String>,
    Query(part): Query<Part>,
) -> Out<Json<Page<Observation>>> {
    let step = part.step_id.as_deref();
    Ok(Json(caller.read(|tx| turn::page(tx, &id, step, &part.cursor, *part.limit))?))
}

async fn summed(caller: Caller, Path(id): Path<String>) -> Out<Json<Summary>> {
    Ok(Json(caller.read(|tx| summary::of_run(tx, &id))?.summary()?))
}

#[derive(Serialize)]
struct Attachments {
    items: Vec<Kept>,
}

async fn attachments(caller: Caller, Path(id): Path<String>) -> Out<Json<Attachments>> {
    Ok(Json(Attachments { items: caller.read(|tx| attach::of_run(tx, &id))? }))
}

async fn attached(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Attach>,
) -> Out<Created<Receipt>> {
    let cases = caller.get::<Cases>();
    Ok(Created(caller.write(|tx| attach::attach(tx, cases, &key, &id, &body))?))
}

async fn cancel(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Command>,
) -> Out<Json<Run>> {
    Ok(Json(caller.write(|tx| run::cancel(tx, &key, &id, &body))?))
}

async fn resume(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Command>,
) -> Out<Json<Run>> {
    Ok(Json(caller.write(|tx| run::resume(tx, &key, &id, &body))?))
}

/// Does the next step of a run now and answers when it ends.
async fn execute(caller: Caller, Path(id): Path<String>, _: Key) -> Out<Json<Run>> {
    caller.require(RUN)?;
    Ok(Json(work::execute(&caller, &id).await?))
}

async fn question(caller: Caller, Body(request): Body<query::Request>) -> Out<Json<query::Answer>> {
    Ok(Json(query::execute(&caller, &request).await?))
}

async fn documents(caller: Caller, Query(asked): Query<search::Asked>) -> Out<Json<search::Found>> {
    Ok(Json(search::search(&caller, &asked)?))
}

async fn operation(
    caller: Caller,
    Path(key): Path<String>,
    Query(asked): Query<Asked>,
) -> Out<Json<Operation>> {
    Ok(Json(caller.read(|tx| store::operation(tx, &key, &asked.request_sha256))?))
}
