use axum::response::{IntoResponse, Response};
use http::{StatusCode, header};

pub struct Asset {
    pub name: &'static str,
    pub hash: &'static str,
    pub bytes: &'static [u8],
}

include!(concat!(env!("OUT_DIR"), "/assets.rs"));

/// Address of an asset. It changes whenever the content changes.
///
/// # Panics
/// When the asset does not exist, which any visit to the page reveals.
pub fn url(name: &str) -> String {
    let asset = find(name).unwrap_or_else(|| panic!("asset {name} missing"));
    format!("/a/{}/{}", asset.hash, asset.name)
}

pub fn find(name: &str) -> Option<&'static Asset> {
    ASSETS.iter().find(|asset| asset.name == name)
}

pub(crate) async fn serve(
    axum::extract::Path((hash, name)): axum::extract::Path<(String, String)>,
) -> Response {
    let Some(asset) = find(&name) else { return StatusCode::NOT_FOUND.into_response() };
    let cache = if asset.hash == hash { "public, max-age=31536000, immutable" } else { "no-cache" };
    ([(header::CONTENT_TYPE, media_type(&name)), (header::CACHE_CONTROL, cache)], asset.bytes)
        .into_response()
}

/// An asset with a permanent address.
pub(crate) fn fixed(name: &str) -> Response {
    let Some(asset) = find(name) else { return StatusCode::NOT_FOUND.into_response() };
    let headers =
        [(header::CONTENT_TYPE, media_type(name)), (header::CACHE_CONTROL, "public, max-age=3600")];
    (headers, asset.bytes).into_response()
}

fn media_type(name: &str) -> &'static str {
    match name.rsplit('.').next().unwrap_or_default() {
        "css" => "text/css; charset=utf-8",
        "js" => "text/javascript; charset=utf-8",
        "json" => "application/json",
        "svg" => "image/svg+xml",
        "woff2" => "font/woff2",
        "png" => "image/png",
        "ico" => "image/x-icon",
        "txt" => "text/plain; charset=utf-8",
        "webmanifest" => "application/manifest+json",
        _ => "application/octet-stream",
    }
}
