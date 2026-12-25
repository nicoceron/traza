//! Messages to other systems.

use serde::{Deserialize, Serialize};
use serde_json::Value;
use traza_kit::{Limit, Str, unchecked};
use traza_web::{Body, Caller, Created, Json, Key, Out, Path, Query, Routes};

use super::{GET, POST};
use crate::webhook::{
    self,
    address::Courier,
    delivery::{self, Attempt, Delivery},
    subscription::{self, Create, Reason, Subscription},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .api(GET, "/v1/webhooks", "webhooks.list", list)
        .api(POST, "/v1/webhooks", "webhooks.create", create)
        .api(GET, "/v1/webhooks/config", "webhooks.configuration", configuration)
        .api(GET, "/v1/webhooks/deliveries", "webhooks.deliveries", deliveries)
        .api(GET, "/v1/webhooks/deliveries/{identity}", "webhooks.delivery", one)
        .api(GET, "/v1/webhooks/deliveries/{identity}/attempts", "webhooks.attempts", attempts)
        .api(POST, "/v1/webhooks/deliveries/{identity}/redrive", "webhooks.redrive", redrive)
        .api(
            GET,
            "/v1/webhooks/changes/{identity}/deliveries",
            "webhooks.change_deliveries",
            of_change,
        )
        .api(GET, "/v1/webhooks/operations/{key}", "webhooks.operation", operation)
        .api(GET, "/v1/webhooks/subscriptions/{identity}", "webhooks.get", get)
        .api(POST, "/v1/webhooks/subscriptions/{identity}/revoke", "webhooks.revoke", revoke)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Listing {
    #[serde(default)]
    after: Str<0, 160>,
    #[serde(default)]
    limit: Limit<50, 100>,
}

unchecked!(Listing);

async fn list(caller: Caller, Query(query): Query<Listing>) -> Out<Json<Vec<Subscription>>> {
    Ok(Json(caller.read(|tx| subscription::list(tx, &query.after, *query.limit))?))
}

/// The only answer that ever carries a secret.
#[derive(Serialize)]
struct Issued {
    subscription: Subscription,
    signing_secret: String,
}

async fn create(caller: Caller, Key(key): Key, Body(body): Body<Create>) -> Out<Created<Issued>> {
    let courier = caller.get::<Courier>();
    let (subscription, signing_secret) =
        caller.write(|tx| subscription::create(tx, courier, &body, &key))?;
    Ok(Created(Issued { subscription, signing_secret }))
}

#[derive(Serialize)]
struct Endpoint {
    key: String,
    host: String,
}

#[derive(Serialize)]
struct Configuration {
    configured: bool,
    endpoints: Vec<Endpoint>,
}

async fn configuration(caller: Caller) -> Out<Json<Configuration>> {
    let courier = caller.get::<Courier>();
    let addresses = caller.read(|tx| {
        webhook::scope(tx)?;
        courier.addresses(tx)
    })?;
    let endpoint =
        |address: webhook::address::Address| Endpoint { host: address.host(), key: address.key };
    let endpoints = addresses.into_iter().take(100).map(endpoint).collect();
    Ok(Json(Configuration { configured: true, endpoints }))
}

async fn deliveries(caller: Caller, Query(query): Query<Listing>) -> Out<Json<Vec<Delivery>>> {
    Ok(Json(caller.read(|tx| delivery::list(tx, &query.after, *query.limit))?))
}

async fn one(caller: Caller, Path(id): Path<String>) -> Out<Json<Delivery>> {
    Ok(Json(caller.read(|tx| delivery::get(tx, &id))?))
}

async fn attempts(caller: Caller, Path(id): Path<String>) -> Out<Json<Vec<Attempt>>> {
    Ok(Json(caller.read(|tx| delivery::attempts(tx, &id))?))
}

async fn redrive(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Reason>,
) -> Out<Json<Delivery>> {
    Ok(Json(caller.write(|tx| delivery::redrive(tx, &id, &body.reason, &key))?))
}

async fn of_change(
    caller: Caller,
    Path(change): Path<String>,
    Query(query): Query<Listing>,
) -> Out<Json<Vec<Delivery>>> {
    let found = caller.read(|tx| delivery::of_change(tx, &change, &query.after, *query.limit))?;
    Ok(Json(found))
}

async fn operation(caller: Caller, Path(key): Path<String>) -> Out<Json<Value>> {
    Ok(Json(caller.read(|tx| webhook::operation(tx, &key))?))
}

async fn get(caller: Caller, Path(id): Path<String>) -> Out<Json<Subscription>> {
    Ok(Json(caller.read(|tx| subscription::get(tx, &id))?))
}

async fn revoke(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Reason>,
) -> Out<Json<Subscription>> {
    Ok(Json(caller.write(|tx| subscription::revoke(tx, &id, &body.reason, &key))?))
}
