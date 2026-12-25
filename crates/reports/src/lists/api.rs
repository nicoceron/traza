//! The JSON contract of private lists.

use http::Method;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_cases::{Cases, request_hash, same_version, work::Revision};
use traza_kit::{Digest, Limit, Page, Result, Str, unchecked};
use traza_web::{Body, Caller, Created, Json, Key, Out, Path, Query, Routes};

use super::{
    commands,
    in_cases::{self, CaseUses},
    intake::{ImportCommit, ImportOptions, ImportPreview},
    model::{
        ChangeList, Changed, CreateList, EditEntry, EntryPage, ExportFile, PrivateList,
        SearchEntries, Version,
    },
    purge::{self, Purge, PurgePlan, PurgeReceipt},
    search, store, transfer,
};

const GET: Method = Method::GET;
const POST: Method = Method::POST;

pub fn routes() -> Routes {
    Routes::new()
        .api(GET, "/v1/private-lists", "private_lists.list", list)
        .api(POST, "/v1/private-lists", "private_lists.create", create)
        .api(GET, "/v1/private-lists/{list_id}", "private_lists.get", get)
        .api(POST, "/v1/private-lists/{list_id}", "private_lists.change", change)
        .api(
            GET,
            "/v1/private-lists/{list_id}/affected-cases",
            "private_lists.affected_cases",
            affected,
        )
        .api(POST, "/v1/private-lists/{list_id}/entries", "private_lists.entries.edit", edit)
        .api(
            POST,
            "/v1/private-lists/{list_id}/entries/search",
            "private_lists.entries.search",
            search,
        )
        .api(
            GET,
            "/v1/private-lists/{list_id}/entries/{entry_id}/history",
            "private_lists.entries.history",
            entry_history,
        )
        .api(POST, "/v1/private-lists/{list_id}/exports", "private_lists.export", export)
        .api(GET, "/v1/private-lists/{list_id}/history", "private_lists.history", history)
        .api(POST, "/v1/private-lists/{list_id}/imports", "private_lists.imports.commit", import)
        .api(
            POST,
            "/v1/private-lists/{list_id}/imports/preview",
            "private_lists.imports.preview",
            preview,
        )
        .api(
            GET,
            "/v1/private-lists/{list_id}/retention/plan",
            "private_lists.retention.plan",
            purge_plan,
        )
        .api(
            POST,
            "/v1/private-lists/{list_id}/retention/purge",
            "private_lists.retention.purge",
            run_purge,
        )
        .api(
            GET,
            "/v1/private-lists/{list_id}/retention/receipt",
            "private_lists.retention.receipt",
            purge_receipt,
        )
        .api(GET, "/v1/private-lists/{list_id}/versions", "private_lists.versions", versions)
        .api(GET, "/v1/private-list-operations/{key}", "private_lists.operation", done)
        .api(
            GET,
            "/v1/private-list-purge-operations/{key}",
            "private_lists.retention.operation",
            purge_done,
        )
        .api(POST, "/v1/workflows/{case_id}/private-lists", "workflows.private_lists", run)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Listing {
    #[serde(default)]
    cursor: Str<0, 160>,
    #[serde(default)]
    limit: Limit<20, 50>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AtRevision {
    #[serde(default)]
    revision: Option<i64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Affected {
    #[serde(default)]
    cursor: Str<0, 330>,
    #[serde(default)]
    limit: Limit<20, 50>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Before {
    #[serde(default)]
    before: Option<i64>,
    #[serde(default)]
    limit: Limit<20, 50>,
}

/// Digest of the request a caller wants to reconcile.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    request_sha256: Digest,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Export {
    #[serde(default)]
    version: Option<i64>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Compare {
    expected_revision: i64,
}
unchecked!(Listing, AtRevision, Affected, Before, Request, Export, Compare);

async fn list(caller: Caller, Query(query): Query<Listing>) -> Out<Json<Page<PrivateList>>> {
    Ok(Json(caller.read(|tx| store::list(tx, &query.cursor, *query.limit))?))
}

async fn create(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<CreateList>,
) -> Out<Created<Changed>> {
    Ok(Created(caller.write(|tx| commands::create(tx, &body, &key))?))
}

async fn get(
    caller: Caller,
    Path(list): Path<String>,
    Query(at): Query<AtRevision>,
) -> Out<Json<PrivateList>> {
    Ok(Json(caller.read(|tx| store::get(tx, &list, at.revision))?))
}

async fn change(
    caller: Caller,
    Path(list): Path<String>,
    Key(key): Key,
    Body(body): Body<ChangeList>,
) -> Out<Json<Changed>> {
    Ok(Json(caller.write(|tx| commands::change(tx, &list, &body, &key))?))
}

async fn affected(
    caller: Caller,
    Path(list): Path<String>,
    Query(query): Query<Affected>,
) -> Out<Json<CaseUses>> {
    let limit = *query.limit;
    Ok(Json(caller.read(|tx| in_cases::cases(tx, &list, true, &query.cursor, limit))?))
}

async fn edit(
    caller: Caller,
    Path(list): Path<String>,
    Key(key): Key,
    Body(body): Body<EditEntry>,
) -> Out<Json<Changed>> {
    Ok(Json(caller.write(|tx| commands::edit(tx, &list, &body, &key))?))
}

async fn search(
    caller: Caller,
    Path(list): Path<String>,
    Body(body): Body<SearchEntries>,
) -> Out<Json<EntryPage>> {
    Ok(Json(caller.read(|tx| search::search(tx, &list, &body))?))
}

async fn entry_history(
    caller: Caller,
    Path((list, entry)): Path<(String, String)>,
) -> Out<Json<Value>> {
    let items = caller.read(|tx| search::entry_history(tx, &list, &entry))?;
    Ok(Json(json!({ "items": items })))
}

async fn export(
    caller: Caller,
    Path(list): Path<String>,
    Body(body): Body<Export>,
) -> Out<Json<ExportFile>> {
    Ok(Json(caller.write(|tx| transfer::export(tx, &list, body.version))?))
}

async fn history(
    caller: Caller,
    Path(list): Path<String>,
    Query(query): Query<Before>,
) -> Out<Json<Page<PrivateList>>> {
    Ok(Json(caller.read(|tx| store::history(tx, &list, query.before, *query.limit))?))
}

async fn versions(
    caller: Caller,
    Path(list): Path<String>,
    Query(query): Query<Before>,
) -> Out<Json<Page<Version>>> {
    Ok(Json(caller.read(|tx| store::versions(tx, &list, query.before, *query.limit))?))
}

async fn preview(
    caller: Caller,
    Path(list): Path<String>,
    Body(body): Body<ImportOptions>,
) -> Out<Json<ImportPreview>> {
    Ok(Json(caller.read(|tx| transfer::preview(tx, &list, &body))?))
}

async fn import(
    caller: Caller,
    Path(list): Path<String>,
    Key(key): Key,
    Body(body): Body<ImportCommit>,
) -> Out<Created<Changed>> {
    Ok(Created(caller.write(|tx| transfer::import(tx, &list, &body, &key))?))
}

async fn done(
    caller: Caller,
    Path(key): Path<String>,
    Query(request): Query<Request>,
) -> Out<Json<Changed>> {
    Ok(Json(caller.read(|tx| commands::operation(tx, &key, &request.request_sha256))?))
}

async fn purge_plan(caller: Caller, Path(list): Path<String>) -> Out<Json<PurgePlan>> {
    Ok(Json(caller.read(|tx| purge::plan(tx, &list))?))
}

async fn run_purge(
    caller: Caller,
    Path(list): Path<String>,
    Key(key): Key,
    Body(body): Body<Purge>,
) -> Out<Json<PurgeReceipt>> {
    let receipt = caller.write(|tx| purge::purge(tx, &list, &body, &key))?;
    // The old pages leave the write-ahead log as well.
    caller.db.checkpoint()?;
    Ok(Json(receipt))
}

async fn purge_receipt(caller: Caller, Path(list): Path<String>) -> Out<Json<PurgeReceipt>> {
    Ok(Json(caller.read(|tx| purge::receipt(tx, &list))?))
}

async fn purge_done(
    caller: Caller,
    Path(key): Path<String>,
    Query(request): Query<Request>,
) -> Out<Json<PurgeReceipt>> {
    Ok(Json(caller.read(|tx| purge::operation(tx, &key, &request.request_sha256))?))
}

async fn run(
    caller: Caller,
    Path(case): Path<String>,
    Key(key): Key,
    Body(body): Body<Compare>,
) -> Out<Json<Revision>> {
    Ok(Json(compare(&caller, &case, body.expected_revision, &key).await?))
}

/// Compares the company of a case with every list its policy names and saves what it finds.
pub async fn compare(
    caller: &Caller,
    case: &str,
    expected: i64,
    key: &traza_db::Key,
) -> Result<Revision> {
    let cases = caller.get::<Cases>();
    let body = Compare { expected_revision: expected };
    let request = request_hash(&format!("private-lists:{case}"), &body);
    let ready = |tx: &traza_db::Tx| -> Result<Result<Revision, Revision>> {
        tx.require("case:write")?;
        store::scope(tx, "private_list:screen")?;
        if let Some(done) = cases.operation(tx, key, &request)? {
            return Ok(Err(done));
        }
        let work = cases.get(tx, case, None)?;
        same_version(work.revision, expected)?;
        in_cases::comparable(&work)?;
        Ok(Ok(work))
    };
    let work = match caller.read(ready)? {
        Ok(work) => work,
        Err(done) => return Ok(done),
    };
    // Looked up outside any transaction because it may read a public source.
    let nit = match in_cases::company(&work)? {
        Some(company) => cases.nit(caller, &company).await?,
        None => None,
    };
    caller.write(|tx| {
        let work = match ready(tx)? {
            Ok(work) => work,
            Err(done) => return Ok(done),
        };
        let draft = in_cases::compose(tx, &work, nit.as_deref())?;
        cases.append(tx, &work, draft, key, &request)
    })
}
