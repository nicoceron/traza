//! Declarations about who owns a company.

use serde::Deserialize;
use traza_cases::Cases;
use traza_kit::{Check, Page, Rule};
use traza_web::{Body, Caller, Created, Json, Key, Out, Path, Query, Routes};

use super::{AtVersion, GET, OfCase, POST, Versions};
use crate::{
    declaration::{self, Create, Declaration, Revise},
    extraction::Judgement,
    ownership::{Summary, Table, inconsistent},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .api(GET, "/v1/ownership", "ownership.list", list)
        .api(POST, "/v1/ownership", "ownership.create", create)
        .api(POST, "/v1/ownership/validate", "ownership.validate", validate)
        .api(GET, "/v1/ownership/{declaration_id}", "ownership.get", get)
        .api(GET, "/v1/ownership/{declaration_id}/history", "ownership.history", history)
        .api(POST, "/v1/ownership/{declaration_id}/revise", "ownership.revise", revise)
        .api(POST, "/v1/ownership/{declaration_id}/review", "ownership.review", review)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Validate {
    table: Table,
}

impl Check for Validate {
    fn check(&self) -> Result<(), Rule> {
        self.table.check()
    }
}

async fn list(caller: Caller, Query(q): Query<OfCase>) -> Out<Json<Page<Declaration>>> {
    Ok(Json(caller.read(|tx| declaration::list(tx, &q.case_id, &q.cursor, *q.limit))?))
}

async fn create(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<Create>,
) -> Out<Created<Declaration>> {
    let cases = caller.get::<Cases>();
    Ok(Created(caller.write(|tx| declaration::create(tx, cases, &body, &key))?))
}

async fn validate(caller: Caller, Body(body): Body<Validate>) -> Out<Json<Summary>> {
    caller.require("case:read")?;
    Ok(Json(body.table.summary().map_err(inconsistent)?))
}

async fn get(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<AtVersion>,
) -> Out<Json<Declaration>> {
    Ok(Json(caller.read(|tx| declaration::get(tx, &id, q.revision))?))
}

async fn history(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<Versions>,
) -> Out<Json<Page<Declaration>>> {
    Ok(Json(caller.read(|tx| declaration::history(tx, &id, q.before, *q.limit))?))
}

async fn revise(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Revise>,
) -> Out<Json<Declaration>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.write(|tx| declaration::revise(tx, cases, &id, &body, &key))?))
}

async fn review(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Judgement>,
) -> Out<Json<Declaration>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.write(|tx| declaration::review(tx, cases, &id, &body, &key))?))
}
