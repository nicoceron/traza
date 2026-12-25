//! Removing what counterparties handed in, once the time to keep it is over.

use serde::Deserialize;
use traza_kit::{Limit, Page, Str, unchecked};
use traza_web::{Body, Caller, Json, Key, Out, Path, Query, Routes};

use super::{AtVersion, GET, POST, Request};
use crate::{
    document::DocumentView,
    receipt::Receipt,
    retention::{self, Plan, Retire},
    work,
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .api(
            GET,
            "/v1/lifecycle/cases/{case_id}/documents",
            "document_retention.documents",
            documents,
        )
        .api(
            GET,
            "/v1/lifecycle/document-operations/{operation_key}",
            "document_retention.operation",
            operation,
        )
        .api(GET, "/v1/lifecycle/documents/{document_id}", "document_retention.metadata", metadata)
        .api(
            GET,
            "/v1/lifecycle/documents/{document_id}/retention-plan",
            "document_retention.plan",
            plan,
        )
        .api(
            POST,
            "/v1/lifecycle/documents/{document_id}/retire",
            "document_retention.retire",
            retire,
        )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct After {
    #[serde(default)]
    after: Str<0, 160>,
    #[serde(default)]
    limit: Limit<20, 50>,
}
unchecked!(After);

async fn documents(
    caller: Caller,
    Path(case): Path<String>,
    Query(q): Query<After>,
) -> Out<Json<Page<DocumentView>>> {
    Ok(Json(caller.read(|tx| retention::documents(tx, &case, &q.after, *q.limit))?))
}

async fn operation(
    caller: Caller,
    Path(key): Path<String>,
    Query(q): Query<Request>,
) -> Out<Json<Receipt>> {
    let key = traza_db::Key::new(key)?;
    Ok(Json(caller.read(|tx| retention::operation(tx, key.as_str(), &q.request_sha256))?))
}

async fn metadata(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<AtVersion>,
) -> Out<Json<DocumentView>> {
    Ok(Json(caller.read(|tx| retention::metadata(tx, &id, q.revision))?))
}

async fn plan(caller: Caller, Path(id): Path<String>) -> Out<Json<Plan>> {
    Ok(Json(caller.read(|tx| retention::plan(tx, &id))?))
}

async fn retire(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Retire>,
) -> Out<Json<DocumentView>> {
    Ok(Json(remove(&caller, &id, &body, &key).await?))
}

/// Erases the file as planned and tries to erase its bytes before answering.
pub(crate) async fn remove(
    caller: &Caller,
    id: &str,
    body: &Retire,
    key: &traza_db::Key,
) -> traza_kit::Result<DocumentView> {
    let view = caller.write(|tx| retention::retire(tx, id, body, key))?;
    if let Err(error) = work::advance(&caller.app, &view.document.tenant_id, id).await {
        tracing::warn!(%error, document = id, "a removed file could not be erased yet");
    }
    caller.read(|tx| retention::metadata(tx, id, None))
}
