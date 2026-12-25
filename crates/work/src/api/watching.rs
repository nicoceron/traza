//! Watches and the changes they find.

use serde::Deserialize;
use traza_cases::Cases;
use traza_kit::{Limit, Page, Str, unchecked};
use traza_web::{Body, Caller, Created, Json, Key, Out, Path, Query, Routes};

use super::{GET, POST, paged};
use crate::{
    change::{
        self, Change, Command, State,
        history::{self, Entry, Kept},
    },
    watch::{
        self, Content, Update, Watch, run,
        schedule::{self, Occurrence},
    },
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .api(GET, "/v1/watches", "watches.list", list)
        .api(POST, "/v1/watches", "watches.create", create)
        .api(GET, "/v1/watches/{watch_id}", "watches.get", get)
        .api(POST, "/v1/watches/{watch_id}", "watches.update", update)
        .api(POST, "/v1/watches/{watch_id}/execute", "watches.execute", execute)
        .api(
            GET,
            "/v1/watches/{watch_id}/occurrences/{dispatch_id}",
            "repeat.watch_occurrence",
            occurrence,
        )
        .api(GET, "/v1/changes", "changes.list", changes)
        .api(GET, "/v1/changes/{change_id}", "changes.get", one_change)
        .api(POST, "/v1/changes/{change_id}", "changes.update", decide)
        .api(GET, "/v1/changes/{change_id}/history", "changes.history", past)
        .api(GET, "/v1/changes/{change_id}/history/{version}", "changes.revision", version)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Listing {
    #[serde(default)]
    cursor: Str<0, 200>,
    #[serde(default)]
    limit: Limit<20, 50>,
    #[serde(default)]
    due_only: bool,
}

async fn list(caller: Caller, Query(query): Query<Listing>) -> Out<Json<Page<Watch>>> {
    let filter = watch::Filter { after: &query.cursor, due_only: query.due_only, case: None };
    Ok(paged(caller.read(|tx| watch::list(tx, &filter, *query.limit))?))
}

async fn create(caller: Caller, Key(key): Key, Body(body): Body<Content>) -> Out<Created<Watch>> {
    let cases = caller.get::<Cases>();
    Ok(Created(caller.write(|tx| watch::create(tx, cases, &body, &key))?))
}

async fn get(caller: Caller, Path(id): Path<String>) -> Out<Json<Watch>> {
    Ok(Json(caller.read(|tx| watch::get(tx, &id))?))
}

async fn update(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Update>,
) -> Out<Json<Watch>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.write(|tx| watch::update(tx, cases, &id, &body, &key))?))
}

async fn execute(caller: Caller, Path(id): Path<String>, Key(_): Key) -> Out<Json<Watch>> {
    caller.require("case:write")?;
    caller.read(|tx| watch::get(tx, &id))?;
    Ok(Json(run::execute(&caller, &id).await?))
}

async fn occurrence(
    caller: Caller,
    Path((watch, dispatch)): Path<(String, String)>,
) -> Out<Json<Occurrence>> {
    Ok(Json(caller.read(|tx| schedule::occurrence(tx, Some(&watch), &dispatch))?))
}

/// `all` or one state.
#[derive(Deserialize, Default)]
#[serde(rename_all = "snake_case")]
enum Which {
    #[default]
    All,
    Open,
    Acknowledged,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Inbox {
    #[serde(default)]
    cursor: Str<0, 1000>,
    #[serde(default)]
    limit: Limit<20, 50>,
    #[serde(default)]
    state: Which,
    #[serde(default)]
    owner: Str<0, 160>,
    #[serde(default)]
    case_id: Str<0, 160>,
}

async fn changes(caller: Caller, Query(query): Query<Inbox>) -> Out<Json<Page<Change>>> {
    let filter = history::Filter {
        state: match query.state {
            Which::All => None,
            Which::Open => Some(State::Open),
            Which::Acknowledged => Some(State::Acknowledged),
        },
        owner: &query.owner,
        case: &query.case_id,
    };
    Ok(Json(caller.read(|tx| history::inbox(tx, &filter, &query.cursor, *query.limit))?))
}

async fn one_change(caller: Caller, Path(id): Path<String>) -> Out<Json<Change>> {
    Ok(Json(caller.read(|tx| change::get(tx, &id))?))
}

async fn decide(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Command>,
) -> Out<Json<Change>> {
    Ok(Json(caller.write(|tx| change::command(tx, &id, &body, &key))?))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Past {
    #[serde(default)]
    cursor: Str<0, 1000>,
    #[serde(default)]
    limit: Limit<10, 20>,
}

unchecked!(Listing, Inbox, Past);

async fn past(
    caller: Caller,
    Path(id): Path<String>,
    Query(query): Query<Past>,
) -> Out<Json<Page<Entry>>> {
    let page = caller.read(|tx| history::of_change(tx, &id, &query.cursor, *query.limit))?;
    Ok(Json(page))
}

async fn version(caller: Caller, Path((id, version)): Path<(String, i64)>) -> Out<Json<Kept>> {
    Ok(Json(caller.read(|tx| history::version(tx, &id, version))?))
}
