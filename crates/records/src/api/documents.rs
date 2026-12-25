//! Files of a case and the values read from them.

use http::{HeaderName, HeaderValue, header};
use serde::Serialize;
use traza_kit::{Error, Identifier, Page, Result};
use traza_web::{
    Body, Caller, Created, Fault, Json, Key, Out, Path, Query, Response, Routes, Upload,
    UploadField,
    axum::{extract::DefaultBodyLimit, handler::Handler, response::IntoResponse},
};

use super::{AtVersion, GET, OfCase, POST, Request, Versions};
use crate::{
    Records,
    document::{self, Document, DocumentView, PageText, Source},
    inspect::{MAX_BYTES, Media},
    intake::{self, Delete, Incoming, Rescan, Team},
    reader::MAX_PAGES,
    receipt::{self, Receipt},
    work,
};

/// Room for the largest file and the fields around it.
pub(crate) const UPLOAD_BODY: usize = MAX_BYTES + 64 * 1024;

pub(super) fn routes() -> Routes {
    let room = || DefaultBodyLimit::max(UPLOAD_BODY);
    Routes::new()
        .api(GET, "/v1/document-operations/{key}", "documents.operation", operation)
        .api(GET, "/v1/documents", "documents.list", list)
        .api(POST, "/v1/documents", "documents.upload", upload.layer(room()))
        .api(GET, "/v1/documents/config", "documents.config", config)
        .api(GET, "/v1/documents/{document_id}", "documents.get", get)
        .api(GET, "/v1/documents/{document_id}/content", "documents.content", content)
        .api(POST, "/v1/documents/{document_id}/delete", "documents.delete", delete)
        .api(GET, "/v1/documents/{document_id}/history", "documents.history", history)
        .api(GET, "/v1/documents/{document_id}/pages/{page_number}", "documents.page", page)
        .api(POST, "/v1/documents/{document_id}/rescan", "documents.rescan", rescan)
}

async fn operation(
    caller: Caller,
    Path(key): Path<String>,
    Query(q): Query<Request>,
) -> Out<Json<Receipt>> {
    let key = traza_db::Key::new(key)?;
    Ok(Json(caller.read(|tx| {
        tx.require("case:read")?;
        receipt::lookup(tx, key.as_str(), &q.request_sha256)
    })?))
}

async fn list(caller: Caller, Query(q): Query<OfCase>) -> Out<Json<Page<DocumentView>>> {
    Ok(Json(caller.read(|tx| document::list(tx, &q.case_id, &q.cursor, *q.limit))?))
}

fn malformed() -> Error {
    Error::invalid("UPLOAD_MALFORMED", "Envía un archivo y sus datos, sin nada más.")
}

/// The only file of an upload that has exactly the expected fields.
pub(super) fn only_file<'a>(upload: &'a Upload, fields: &[&str]) -> Result<&'a UploadField> {
    let expected = upload.fields.len() == fields.len()
        && fields.iter().all(|name| upload.fields.get(*name).is_some_and(|all| all.len() == 1));
    match upload.files.as_slice() {
        [file] if expected && file.name == "file" => Ok(file),
        [] => Err(Error::invalid("UPLOAD_EMPTY", "Falta el archivo o está vacío.")),
        _ => Err(malformed()),
    }
}

/// An upload whose failures carry the codes of this contract.
pub(crate) fn arrived(upload: Result<Upload, Fault>) -> Result<Upload> {
    upload.map_err(
        |Fault(error)| {
            if error.status() == 413 { crate::inspect::too_large() } else { malformed() }
        },
    )
}

async fn upload(
    caller: Caller,
    Key(key): Key,
    upload: Result<Upload, Fault>,
) -> Out<Created<DocumentView>> {
    let upload = arrived(upload)?;
    let file = only_file(&upload, &["case_id", "provenance"])?;
    let wrong =
        || Error::invalid("UPLOAD_FIELD_INVALID", "Revisa el caso y el origen del archivo.");
    let case_id = upload.text("case_id").and_then(|id| Identifier::new(id).ok());
    let provenance = upload.text("provenance").and_then(Source::parse);
    let bearer = Team {
        caller: &caller,
        case_id: case_id.ok_or_else(wrong)?,
        provenance: provenance.ok_or_else(wrong)?,
    };
    let file = Incoming::new(file)?;
    Ok(Created(intake::receive(&caller.app, &bearer, &file, &key).await?))
}

/// What this installation can do with files. Nothing here says that something was done.
#[derive(Serialize)]
pub(crate) struct Capabilities {
    accepted_media_types: &'static [Media],
    max_upload_bytes: usize,
    max_pages: usize,
    storage_configured: bool,
    pub scanner_configured: bool,
    portal_configured: bool,
    email_delivery: &'static str,
}

async fn config(caller: Caller) -> Out<Json<Capabilities>> {
    caller.require("case:read")?;
    Ok(Json(Capabilities {
        accepted_media_types: Media::ALL,
        max_upload_bytes: MAX_BYTES,
        max_pages: MAX_PAGES,
        storage_configured: true,
        scanner_configured: caller.get::<Records>().antivirus.is_some(),
        portal_configured: true,
        email_delivery: "not_configured",
    }))
}

async fn get(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<AtVersion>,
) -> Out<Json<DocumentView>> {
    Ok(Json(caller.read(|tx| document::get(tx, &id, q.revision))?))
}

async fn history(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<Versions>,
) -> Out<Json<Page<Document>>> {
    Ok(Json(caller.read(|tx| document::history(tx, &id, q.before, *q.limit))?))
}

async fn page(caller: Caller, Path((id, number)): Path<(String, u32)>) -> Out<Json<PageText>> {
    Ok(Json(caller.read(|tx| document::page(tx, &id, number))?))
}

async fn content(caller: Caller, Path(id): Path<String>) -> Out<Response> {
    Ok(download(&caller, &id).await?)
}

/// The original file, always as a download with the name it came with. No browser can open it as
/// a page of Traza, whatever it contains.
pub(crate) async fn download(caller: &Caller, id: &str) -> Result<Response> {
    let records = caller.get::<Records>();
    let antivirus = records.antivirus.is_some();
    let DocumentView { document, display_name, .. } = caller.write(|tx| {
        let document = intake::access(tx, id, antivirus)?;
        document::view(tx, document)
    })?;
    let object = document.object.clone();
    let bytes = records.disk(move |files| files.open(&object)).await;
    let bytes = bytes.map_err(|error| work::damaged(&error))?;
    let ending = document.media_type.extensions()[0];
    let mut name = format!("attachment; filename=\"documento-{}.{ending}\"", document.document_id);
    if let Some(original) = &display_name {
        name.push_str(&format!("; filename*=UTF-8''{}", crate::escaped(original)));
    }
    let headers: [(HeaderName, HeaderValue); 7] = [
        (header::CONTENT_TYPE, HeaderValue::from_static(document.media_type.as_str())),
        (header::CONTENT_DISPOSITION, HeaderValue::from_str(&name).map_err(Error::internal)?),
        (header::CACHE_CONTROL, HeaderValue::from_static("no-store, private")),
        (header::REFERRER_POLICY, HeaderValue::from_static("no-referrer")),
        (header::CONTENT_SECURITY_POLICY, HeaderValue::from_static("sandbox; default-src 'none'")),
        (header::X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff")),
        (
            header::ETAG,
            HeaderValue::from_str(&format!("\"{}\"", document.object.sha256))
                .map_err(Error::internal)?,
        ),
    ];
    Ok((headers, bytes).into_response())
}

async fn rescan(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Rescan>,
) -> Out<Json<DocumentView>> {
    let view = caller.write(|tx| intake::rescan(tx, &id, &body, &key))?;
    work::soon(&caller.app, &view.document.tenant_id, &id);
    Ok(Json(view))
}

async fn delete(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Delete>,
) -> Out<Json<DocumentView>> {
    Ok(Json(remove(&caller, &id, &body, &key).await?))
}

/// Removes a file and tries to erase its bytes before answering.
pub(crate) async fn remove(
    caller: &Caller,
    id: &str,
    body: &Delete,
    key: &traza_db::Key,
) -> Result<DocumentView> {
    let view = caller.write(|tx| intake::delete(tx, id, body, key))?;
    if let Err(error) = work::advance(&caller.app, &view.document.tenant_id, id).await {
        tracing::warn!(%error, document = id, "a removed file could not be erased yet");
    }
    caller.read(|tx| document::get(tx, id, None))
}
