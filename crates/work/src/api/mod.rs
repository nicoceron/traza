//! The JSON contract of repeated work.

mod batches;
mod watching;
mod webhooks;

use http::Method;
use serde::Deserialize;
use serde_json::Value;
use traza_kit::{Check, Digest, Limit, Page, Rule, Str, rule, unchecked};
use traza_web::{Body, Caller, Created, Json, Key, Out, Path, Query, Routes};

use crate::{
    portfolio::{self, Content, Coverage, Portfolio, Update},
    store,
    unfinished::{self, Kind, Unfinished},
};

pub(crate) use batches::sent;

const GET: Method = Method::GET;
const POST: Method = Method::POST;

pub fn routes() -> Routes {
    Routes::new()
        .api(GET, "/v1/portfolios", "portfolios.list", list)
        .api(POST, "/v1/portfolios", "portfolios.create", create)
        .api(GET, "/v1/portfolios/{portfolio_id}", "portfolios.get", get)
        .api(POST, "/v1/portfolios/{portfolio_id}", "portfolios.update", update)
        .api(GET, "/v1/portfolios/{portfolio_id}/watches", "portfolios.watches", watches)
        .api(GET, "/v1/repeat-operations/{operation_key}", "repeated_work.operation", operation)
        .api(GET, "/v1/unfinished-work", "workspace.unfinished", pending)
        .merge(batches::routes())
        .merge(watching::routes())
        .merge(webhooks::routes())
}

/// One part of a list by identifier.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Listing {
    #[serde(default)]
    cursor: Str<0, 200>,
    #[serde(default)]
    limit: Limit<20, 50>,
}

/// The version of a record that a command is about.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Version {
    expected_version: i64,
}

impl Check for Version {
    fn check(&self) -> Result<(), Rule> {
        rule!(self.expected_version >= 1, "VERSION_INVALID", "expected_version");
        Ok(())
    }
}

unchecked!(Listing, Asked, Pending);

fn paged<T>((items, next_cursor): (Vec<T>, Option<String>)) -> Json<Page<T>> {
    Json(Page { items, next_cursor })
}

async fn list(caller: Caller, Query(query): Query<Listing>) -> Out<Json<Page<Portfolio>>> {
    Ok(paged(caller.read(|tx| portfolio::list(tx, &query.cursor, *query.limit))?))
}

async fn create(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<Content>,
) -> Out<Created<Portfolio>> {
    Ok(Created(caller.write(|tx| portfolio::create(tx, &body, &key))?))
}

async fn get(caller: Caller, Path(id): Path<String>) -> Out<Json<Portfolio>> {
    Ok(Json(caller.read(|tx| portfolio::get(tx, &id))?))
}

async fn update(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Update>,
) -> Out<Json<Portfolio>> {
    let saved = caller.write(|tx| {
        portfolio::get(tx, &id)?;
        portfolio::update(tx, &id, &body, &key)
    })?;
    Ok(Json(saved))
}

async fn watches(caller: Caller, Path(id): Path<String>) -> Out<Json<Coverage>> {
    Ok(Json(caller.read(|tx| portfolio::coverage(tx, &id))?))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    request_sha256: Digest,
}

async fn operation(
    caller: Caller,
    Path(key): Path<String>,
    Query(asked): Query<Asked>,
) -> Out<Json<Value>> {
    Ok(Json(caller.read(|tx| store::receipt(tx, &key, &asked.request_sha256))?))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Pending {
    #[serde(default)]
    kind: Option<Kind>,
    #[serde(default)]
    limit: Limit<5, 50>,
    #[serde(default)]
    cursor: Option<Str<0, 2000>>,
}

async fn pending(caller: Caller, Query(query): Query<Pending>) -> Out<Json<Unfinished>> {
    let cursor = query.cursor.as_deref();
    Ok(Json(caller.read(|tx| unfinished::list(tx, query.kind, cursor, *query.limit))?))
}
