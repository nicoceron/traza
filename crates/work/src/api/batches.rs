//! Batches.

use http::{HeaderValue, header};
use serde::Deserialize;
use traza_cases::Cases;
use traza_kit::{Check, Page, Result, Rule, rule};
use traza_web::{
    Body, Caller, Created, Json, Key, Out, Path, Query, Response, Routes,
    axum::response::IntoResponse,
};

use super::{GET, Listing, POST, Version, paged};
use crate::batch::{
    self, Batch, Order,
    export::{self, ExportFile, Format},
    file::{self, File, FilePreview},
    preview::{self, Confirm, Input, Preview},
    run::{self, Execute},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .api(GET, "/v1/batches", "batches.list", list)
        .api(POST, "/v1/batches", "batches.create", create)
        .api(POST, "/v1/batches/import/preview", "batches.import_preview", read)
        .api(POST, "/v1/batches/preview", "batches.preview", look)
        .api(GET, "/v1/batches/{batch_id}", "batches.get", get)
        .api(POST, "/v1/batches/{batch_id}/cancel", "batches.cancel", cancel)
        .api(POST, "/v1/batches/{batch_id}/execute", "batches.execute", execute)
        .api(GET, "/v1/batches/{batch_id}/export", "batches.export", download)
        .api(POST, "/v1/batches/{batch_id}/resume", "batches.resume", resume)
}

async fn list(caller: Caller, Query(query): Query<Listing>) -> Out<Json<Page<Batch>>> {
    Ok(paged(caller.read(|tx| batch::list(tx, &query.cursor, *query.limit))?))
}

async fn read(caller: Caller, Body(body): Body<File>) -> Out<Json<FilePreview>> {
    caller.require("case:read")?;
    Ok(Json(file::preview(&body)?))
}

async fn look(caller: Caller, Body(body): Body<Input>) -> Out<Json<Preview>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.read(|tx| preview::preview(tx, cases, &body))?))
}

async fn create(caller: Caller, Key(key): Key, Body(body): Body<Confirm>) -> Out<Created<Batch>> {
    let cases = caller.get::<Cases>();
    Ok(Created(caller.write(|tx| batch::create(tx, cases, &body, &key))?))
}

async fn get(caller: Caller, Path(id): Path<String>) -> Out<Json<Batch>> {
    Ok(Json(caller.read(|tx| batch::get(tx, &id))?))
}

fn command(
    caller: &Caller,
    id: &str,
    order: Order,
    version: i64,
    key: &traza_db::Key,
) -> Result<Batch> {
    let cases = caller.get::<Cases>();
    caller.write(|tx| {
        batch::get(tx, id)?;
        batch::command(tx, cases, id, order, version, key)
    })
}

async fn cancel(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Version>,
) -> Out<Json<Batch>> {
    Ok(Json(command(&caller, &id, Order::Cancel, body.expected_version, &key)?))
}

async fn resume(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Version>,
) -> Out<Json<Batch>> {
    Ok(Json(command(&caller, &id, Order::Resume, body.expected_version, &key)?))
}

async fn execute(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Option<Execute>>,
) -> Out<Json<Batch>> {
    Ok(Json(run::execute(&caller, &id, body.unwrap_or_default(), &key).await?))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Exported {
    version: i64,
    format: Format,
}

impl Check for Exported {
    fn check(&self) -> Result<(), Rule> {
        rule!(self.version >= 1, "VERSION_INVALID", "version");
        Ok(())
    }
}

async fn download(
    caller: Caller,
    Path(id): Path<String>,
    Query(query): Query<Exported>,
) -> Out<Response> {
    let file = caller.write(|tx| export::export(tx, &id, query.version, query.format))?;
    Ok(sent(file))
}

/// The file as a download that no browser opens as a page.
pub(crate) fn sent(file: ExportFile) -> Response {
    let text = |value: String| {
        HeaderValue::try_from(value).unwrap_or(HeaderValue::from_static("attachment"))
    };
    let headers = [
        (header::CONTENT_TYPE, HeaderValue::from_static(file.content_type)),
        (header::CONTENT_DISPOSITION, text(format!("attachment; filename=\"{}\"", file.name))),
        (header::CACHE_CONTROL, HeaderValue::from_static("no-store, private")),
        (header::ETAG, text(format!("\"{}\"", file.sha256))),
        (header::X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff")),
        (header::CONTENT_SECURITY_POLICY, HeaderValue::from_static("sandbox; default-src 'none'")),
    ];
    (headers, file.body).into_response()
}
