//! What the outside company can do with its link.

use serde::Deserialize;
use serde_json::{Value, json};
use traza_db::Actor;
use traza_kit::unchecked;
use traza_web::{
    Body, Created, Fault, Json, Key, Out, Path, Response, Routes, Shared, Upload,
    axum::{
        extract::{DefaultBodyLimit, FromRequest, Request},
        handler::Handler,
    },
};

use super::{
    GET, POST,
    documents::{UPLOAD_BODY, arrived, only_file},
};
use crate::{
    intake::{self, Incoming},
    portal::{self, Guest, PortalView, SaveAnswers, Submission, Submit},
    slug::Slug,
    visitor::{Visitor, forget, remember},
    work,
};

pub(super) fn routes() -> Routes {
    let room = DefaultBodyLimit::max(UPLOAD_BODY);
    Routes::new()
        .api(POST, "/v1/submissions/exchange", "portal.exchange", exchange)
        .api(GET, "/v1/submissions/current", "portal.current", current)
        .api(POST, "/v1/submissions/current/draft", "portal.draft", draft)
        .api(POST, "/v1/submissions/current/documents", "portal.upload", upload.layer(room))
        .api(
            POST,
            "/v1/submissions/current/documents/{document_id}/remove",
            "portal.remove_document",
            remove,
        )
        .api(POST, "/v1/submissions/current/submit", "portal.submit", submit)
        .api(POST, "/v1/submissions/current/close", "portal.close", close)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Exchange {
    token: String,
}
unchecked!(Exchange);

fn look(visitor: &Visitor, session: &str) -> Out<PortalView> {
    let antivirus = visitor.antivirus();
    Ok(visitor.app.db.read(&visitor.who, |tx| portal::look(tx, session, antivirus))?)
}

async fn exchange(visitor: Visitor, Body(body): Body<Exchange>) -> Out<Response> {
    let app = &visitor.app;
    let session = portal::exchange(app, &visitor.who, &body.token, visitor.previous())?;
    let view = look(&visitor, &session.token)?;
    Ok(remember(app, Json(view), &session)?)
}

async fn current(visitor: Visitor) -> Out<Json<PortalView>> {
    Ok(Json(look(&visitor, visitor.session()?)?))
}

async fn draft(
    visitor: Visitor,
    Key(key): Key,
    Body(body): Body<SaveAnswers>,
) -> Out<Json<PortalView>> {
    let session = visitor.session()?;
    visitor.app.db.write(&visitor.who, |tx| portal::save(tx, session, &body, &key))?;
    Ok(Json(look(&visitor, session)?))
}

/// Reads the file only after checking the session, so strangers cannot fill the memory.
async fn upload(visitor: Visitor, Key(key): Key, request: Request) -> Out<Created<PortalView>> {
    let session = visitor.session()?;
    look(&visitor, session)?;
    let upload: Result<Upload, Fault> = Upload::from_request(request, &visitor.app).await;
    let upload = arrived(upload)?;
    let file = Incoming::new(only_file(&upload, &["requirement_key"])?)?;
    let slot = Slug::new(upload.text("requirement_key").unwrap_or_default());
    let slot = slot.map_err(|_| portal::not_requested())?;
    receive(&visitor.app, &visitor.who, session, slot, &file, &key).await?;
    Ok(Created(look(&visitor, session)?))
}

/// Keeps a file that came through a link.
pub(crate) async fn receive(
    app: &Shared,
    who: &Actor,
    session: &str,
    slot: Slug,
    file: &Incoming,
    key: &traza_db::Key,
) -> traza_kit::Result<()> {
    let bearer = Guest { app, who: who.clone(), session, slot };
    intake::receive(app, &bearer, file, key).await.map(drop)
}

async fn remove(visitor: Visitor, Path(id): Path<String>, Key(key): Key) -> Out<Json<PortalView>> {
    let session = visitor.session()?;
    withdraw(&visitor, session, &id, &key).await?;
    Ok(Json(look(&visitor, session)?))
}

/// Takes back a file and tries to erase its bytes before answering.
pub(crate) async fn withdraw(
    visitor: &Visitor,
    session: &str,
    id: &str,
    key: &traza_db::Key,
) -> traza_kit::Result<()> {
    let app = &visitor.app;
    let gone = app.db.write(&visitor.who, |tx| portal::remove(tx, session, id, key))?;
    if let Err(error) = work::advance(app, &gone.tenant_id, id).await {
        tracing::warn!(%error, document = id, "a removed file could not be erased yet");
    }
    Ok(())
}

async fn submit(
    visitor: Visitor,
    Key(key): Key,
    Body(body): Body<Submit>,
) -> Out<Json<Submission>> {
    let session = visitor.session()?;
    Ok(Json(visitor.app.db.write(&visitor.who, |tx| portal::submit(tx, session, &body, &key))?))
}

async fn close(visitor: Visitor) -> Out<Response> {
    if let Some(session) = visitor.previous() {
        visitor.app.db.write(&visitor.who, |tx| portal::close(tx, session))?;
    }
    let answer: Json<Value> = Json(json!({"closed": true}));
    Ok(forget(&visitor.app, answer)?)
}
