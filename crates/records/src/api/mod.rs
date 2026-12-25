//! The JSON contract of documents, forms, requests, the counterparty's side and ownership.

pub(crate) mod documents;
mod kyb;
mod ownership;
pub(crate) mod portal;
pub(crate) mod retention;
mod values;

use http::Method;
use serde::Deserialize;
use traza_kit::{Digest, Limit, Str, unchecked};
use traza_web::Routes;

const GET: Method = Method::GET;
const POST: Method = Method::POST;

pub(crate) fn routes() -> Routes {
    Routes::new()
        .merge(documents::routes())
        .merge(values::routes())
        .merge(kyb::routes())
        .merge(portal::routes())
        .merge(ownership::routes())
        .merge(retention::routes())
}

/// Digest of the request a caller wants to reconcile.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    request_sha256: Digest,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AtVersion {
    #[serde(default)]
    revision: Option<i64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct OfCase {
    case_id: traza_kit::Identifier,
    #[serde(default)]
    cursor: Str<0, 160>,
    #[serde(default)]
    limit: Limit<20, 50>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Versions {
    #[serde(default)]
    before: Option<i64>,
    #[serde(default)]
    limit: Limit<20, 50>,
}
unchecked!(Request, AtVersion, OfCase, Versions);
