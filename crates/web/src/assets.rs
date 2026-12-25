use axum::response::{IntoResponse, Response};
use http::{StatusCode, header};
use parking_lot::RwLock;

pub struct Asset {
    pub name: &'static str,
    pub hash: &'static str,
    pub bytes: &'static [u8],
}

include!(concat!(env!("OUT_DIR"), "/assets.rs"));

/// Files that other crates brought with [`add`].
static ADDED: RwLock<Vec<&'static Asset>> = RwLock::new(Vec::new());

/// Serves files embedded by another crate like the ones of this crate: at addresses that change
/// with their content, so browsers keep them for a year. Files added together share one folder
/// and can import each other by name. A name that is already served keeps its first content.
///
/// Call it while the application is being assembled, before the first page.
pub fn add(files: &[(&'static str, &'static [u8])]) {
    let all: Vec<String> = files.iter().map(|(_, bytes)| traza_kit::sha256(bytes)).collect();
    let hash: &'static str = traza_kit::sha256(all.concat())[..12].to_owned().leak();
    let mut added = ADDED.write();
    for (name, bytes) in files {
        if !added.iter().any(|asset| asset.name == *name) {
            added.push(Box::leak(Box::new(Asset { name, hash, bytes })));
        }
    }
}

/// Address of an asset. It changes whenever the content changes.
///
/// # Panics
/// When the asset does not exist, which any visit to the page reveals.
pub fn url(name: &str) -> String {
    let asset = find(name).unwrap_or_else(|| panic!("asset {name} missing"));
    format!("/a/{}/{}", asset.hash, asset.name)
}

pub fn find(name: &str) -> Option<&'static Asset> {
    ASSETS
        .iter()
        .find(|asset| asset.name == name)
        .or_else(|| ADDED.read().iter().copied().find(|asset| asset.name == name))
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
        "js" | "mjs" => "text/javascript; charset=utf-8",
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
