//! What each person was writing and has not saved.

use serde::Deserialize;
use traza_kit::{Digest, Error, Limit, Page, Result, Str, unchecked};
use traza_web::{Body, Caller, Json, Key, Out, Path, Query, Routes};

use super::{GET, POST};
use crate::drafts::{self, Discard, Receipt, Record, Save, Summary};

pub(super) fn routes() -> Routes {
    const ONE: &str = "/v1/drafts/{draft_id}";
    Routes::new()
        .api(GET, "/v1/drafts", "drafts.list", list)
        .api(GET, "/v1/draft-operations/{key}", "drafts.operation", operation)
        .api(GET, ONE, "drafts.get", get)
        .api(POST, ONE, "drafts.save", save)
        .api(POST, &format!("{ONE}/discard"), "drafts.discard", discard)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    #[serde(default)]
    limit: Limit<20, 50>,
    #[serde(default)]
    cursor: Str<0, 2000>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Sent {
    request_sha256: Digest,
}
unchecked!(Asked, Sent);

fn exact(id: &str) -> Result<()> {
    let hash = id.strip_prefix("draft-").unwrap_or_default();
    if hash.len() == 40 && hash.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) {
        return Ok(());
    }
    Err(Error::invalid("DRAFT_ID_INVALID", "Ese identificador de borrador no es válido."))
}

async fn list(caller: Caller, Query(asked): Query<Asked>) -> Out<Json<Page<Summary>>> {
    Ok(Json(caller.read(|tx| drafts::list(tx, Some(&asked.cursor), *asked.limit))?))
}

async fn get(caller: Caller, Path(id): Path<String>) -> Out<Json<Record>> {
    exact(&id)?;
    Ok(Json(caller.read(|tx| drafts::get(tx, &id))?))
}

async fn operation(
    caller: Caller,
    Path(key): Path<String>,
    Query(sent): Query<Sent>,
) -> Out<Json<Receipt>> {
    Ok(Json(caller.read(|tx| drafts::operation(tx, &key, &sent.request_sha256))?))
}

async fn save(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Save>,
) -> Out<Json<Receipt>> {
    exact(&id)?;
    Ok(Json(caller.write(|tx| drafts::save(tx, &id, body, &key))?))
}

async fn discard(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Discard>,
) -> Out<Json<Receipt>> {
    exact(&id)?;
    Ok(Json(caller.write(|tx| drafts::discard(tx, &id, &body, &key))?))
}
