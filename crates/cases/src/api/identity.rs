//! Whether two saved records are the same company.

use serde::Deserialize;
use traza_kit::{Digest, Limit, Page, Str, unchecked};
use traza_web::{Body, Caller, Created, Json, Key, Out, Path, Query, Routes};

use super::{GET, POST};
use crate::{
    Cases,
    identity::{CreateMapping, Mapping, MappingView, ReplaceObservations, ReviewMapping},
};

pub(super) fn routes() -> Routes {
    const ONE: &str = "/v1/identity-mappings/{mapping_id}";
    Routes::new()
        .api(GET, "/v1/identity-mappings", "identity_mappings.list", list)
        .api(POST, "/v1/identity-mappings", "identity_mappings.create", create)
        .api(GET, ONE, "identity_mappings.get", get)
        .api(GET, &format!("{ONE}/history"), "identity_mappings.history", history)
        .api(GET, &format!("{ONE}/conflicts"), "identity_mappings.conflicts", conflicts)
        .api(POST, &format!("{ONE}/review"), "identity_mappings.review", review)
        .api(POST, &format!("{ONE}/observations"), "identity_mappings.replace", replace)
        .api(
            GET,
            "/v1/identity-mapping-operations/{operation_key}",
            "identity_mappings.operation",
            operation,
        )
}

type Size = Limit<20, 20>;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct OfCase {
    subject_case_id: Str<1, 160>,
    #[serde(default)]
    cursor: Str<0, 160>,
    #[serde(default)]
    limit: Size,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Exact {
    revision: Option<i64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Before {
    before: Option<i64>,
    #[serde(default)]
    limit: Size,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct After {
    #[serde(default)]
    cursor: Str<0, 160>,
    #[serde(default)]
    limit: Size,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Sent {
    request_sha256: Digest,
}
unchecked!(OfCase, Exact, Before, After, Sent);

async fn list(caller: Caller, Query(asked): Query<OfCase>) -> Out<Json<Page<MappingView>>> {
    let cases = caller.get::<Cases>();
    Ok(Json(
        caller
            .read(|tx| cases.mappings(tx, &asked.subject_case_id, &asked.cursor, *asked.limit))?,
    ))
}

async fn create(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<CreateMapping>,
) -> Out<Created<Mapping>> {
    let cases = caller.get::<Cases>();
    Ok(Created(caller.write(|tx| cases.create_mapping(tx, &body, &key))?))
}

async fn get(
    caller: Caller,
    Path(id): Path<String>,
    Query(asked): Query<Exact>,
) -> Out<Json<MappingView>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.read(|tx| cases.mapping_view(tx, &id, asked.revision))?))
}

async fn history(
    caller: Caller,
    Path(id): Path<String>,
    Query(asked): Query<Before>,
) -> Out<Json<Page<Mapping>>> {
    let cases = caller.get::<Cases>();
    let limit = *asked.limit;
    Ok(Json(caller.read(|tx| cases.mapping_history(tx, &id, asked.before, limit))?))
}

async fn conflicts(
    caller: Caller,
    Path(id): Path<String>,
    Query(asked): Query<After>,
) -> Out<Json<Page<MappingView>>> {
    let cases = caller.get::<Cases>();
    let limit = *asked.limit;
    Ok(Json(caller.read(|tx| cases.mapping_conflicts(tx, &id, &asked.cursor, limit))?))
}

async fn review(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<ReviewMapping>,
) -> Out<Json<Mapping>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.write(|tx| cases.review_mapping(tx, &id, &body, &key))?))
}

async fn replace(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<ReplaceObservations>,
) -> Out<Json<Mapping>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.write(|tx| cases.replace_observations(tx, &id, &body, &key))?))
}

async fn operation(
    caller: Caller,
    Path(key): Path<String>,
    Query(asked): Query<Sent>,
) -> Out<Json<Mapping>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.read(|tx| cases.mapping_operation(tx, &key, &asked.request_sha256))?))
}
