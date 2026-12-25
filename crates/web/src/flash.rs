//! One message that survives a redirect.

use axum::response::{IntoResponse, Response};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use http::{HeaderMap, HeaderValue, StatusCode, header};

pub(crate) const COOKIE: &str = "traza-flash";

/// Cookies that keep someone signed in. The first one only travels over https; the second is for
/// installations that answer on a private network without it.
pub const SESSION_COOKIES: [&str; 2] = ["__Host-cpdi-session", "traza-session"];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Flash(pub String);

impl Flash {
    pub(crate) fn read(headers: &HeaderMap) -> Option<Self> {
        let raw = cookie(headers, COOKIE)?;
        let bytes = URL_SAFE_NO_PAD.decode(raw).ok()?;
        String::from_utf8(bytes).ok().filter(|text| text.len() <= 400).map(Self)
    }

    fn header(&self) -> String {
        let value = URL_SAFE_NO_PAD.encode(&self.0);
        format!("{COOKIE}={value}; Path=/; Max-Age=60; HttpOnly; SameSite=Lax")
    }
}

/// Value of one request cookie.
pub fn cookie<'a>(headers: &'a HeaderMap, name: &str) -> Option<&'a str> {
    headers
        .get_all(header::COOKIE)
        .iter()
        .filter_map(|value| value.to_str().ok())
        .flat_map(|value| value.split(';'))
        .filter_map(|pair| pair.trim().split_once('='))
        .find(|(key, _)| *key == name)
        .map(|(_, value)| value)
}

/// Sends the person to another page after a change.
pub fn redirect(to: impl AsRef<str>) -> Response {
    let location = HeaderValue::from_str(to.as_ref()).unwrap_or(HeaderValue::from_static("/"));
    (StatusCode::SEE_OTHER, [(header::LOCATION, location)]).into_response()
}

/// For an address that is no longer the one of its page. Browsers and search engines learn the new
/// one.
pub fn moved(to: impl AsRef<str>) -> Response {
    let mut response = redirect(to);
    *response.status_mut() = StatusCode::MOVED_PERMANENTLY;
    response
}

/// Like [`redirect`], leaving a short confirmation on the next page.
pub fn redirect_with(to: impl AsRef<str>, message: impl Into<String>) -> Response {
    let mut response = redirect(to);
    if let Ok(value) = HeaderValue::from_str(&Flash(message.into()).header()) {
        response.headers_mut().append(header::SET_COOKIE, value);
    }
    response
}
