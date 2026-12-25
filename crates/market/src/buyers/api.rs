use chrono::NaiveDate;
use http::Method;
use serde::Deserialize;
use serde_json::{Value, json};
use traza_cases::{
    buyer::{BuyerScope, Channel, OpportunityEvidence, Order, Phase, SaveOpportunity},
    opportunity,
};
use traza_kit::{Error, Result, Str, digest, unchecked};
use traza_source::capability;
use traza_web::{Body, Caller, Created, Json, Key, Out, Query, Routes};

use super::{discover, snapshots};

pub fn routes() -> Routes {
    Routes::new()
        .api(Method::GET, "/v1/buyer-discovery", "buyers.discover", search)
        .api(Method::GET, "/v1/buyer-preview", "buyers.preview", preview)
        .api(Method::POST, "/v1/cases/from-opportunity", "cases.opportunity.create", save)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Search {
    stage: Phase,
    term: Str<3, 80>,
    year: i32,
    department: Option<Str<2, 2>>,
    limit: Option<u8>,
    order: Option<Order>,
    window_start: Option<NaiveDate>,
    page: Option<u8>,
    revision: Option<Str<1, 20>>,
    buyer_channel: Option<Channel>,
}
unchecked!(Search);

async fn search(caller: Caller, Query(query): Query<Search>) -> Out<Json<Value>> {
    caller.require("entity:read")?;
    if query.buyer_channel.is_some_and(|channel| channel != Channel::Public) {
        return Err(Error::invalid(
            "BUYER_CHANNEL_UNSUPPORTED",
            "SECOP II no dice qué compran las empresas privadas ni los hogares.",
        )
        .into());
    }
    let scope = BuyerScope {
        stage: query.stage,
        term: query.term,
        year: query.year,
        department: query.department,
        limit: query.limit.unwrap_or(20),
        order: query.order,
        window_start: query.window_start,
        page: query.page,
        revision: query.revision,
    };
    let found = discover::discover(&caller.app, &scope).await?;
    Ok(Json(json!({"snapshot": found.snapshot, "cache_state": found.cache_state})))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Typing {
    stage: Phase,
    term: Str<3, 80>,
    year: i32,
}
unchecked!(Typing);

async fn preview(caller: Caller, Query(query): Query<Typing>) -> Out<Json<Value>> {
    caller.require("entity:read")?;
    let scope = BuyerScope {
        stage: query.stage,
        term: query.term,
        year: query.year,
        department: None,
        limit: 10,
        order: None,
        window_start: None,
        page: None,
        revision: None,
    };
    traza_kit::Check::check(&scope).map_err(|rule| discover::invalid(rule.code))?;
    let app = caller.app.clone();
    let found = tokio::task::spawn_blocking(move || {
        discover::preview(&app, scope.stage, &scope.term, scope.year)
    });
    Ok(Json(found.await.map_err(Error::internal)??))
}

async fn save(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<SaveOpportunity>,
) -> Out<Created<OpportunityEvidence>> {
    Ok(Created(save_opportunity(&caller, &body, &key)?))
}

/// Saves the chosen records of a sealed search as a new case. Repeating the request returns
/// the same case even after the search was forgotten.
fn save_opportunity(
    caller: &Caller,
    body: &SaveOpportunity,
    key: &traza_db::Key,
) -> Result<OpportunityEvidence> {
    caller.require("case:create")?;
    match caller.read(|tx| opportunity::operation(tx, key, &digest(body))) {
        Err(error) if error.is("OPPORTUNITY_OPERATION_NOT_FOUND") => {}
        done => return done,
    }
    capability::require(&caller.app, capability::BUYERS)?;
    caller.write(|tx| {
        let snapshot = snapshots::find(tx, caller.get(), &body.snapshot_id)?;
        opportunity::save(tx, body, &snapshot, key)
    })
}
