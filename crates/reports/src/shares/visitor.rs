//! Someone from outside, known only by the cookie that opening their link left.

use http::{HeaderValue, header, request::Parts};
use traza_db::Actor;
use traza_kit::{At, Error, Result};
use traza_web::{
    App, Fault, Req, Response, Shared,
    axum::{extract::FromRequestParts, response::IntoResponse},
    cookie,
};

use super::guest::{Session, ended};

/// The visitor of a request. Whoever is signed in to the workspace on the same browser does not
/// matter here: a link never gains or loses anything from it.
pub(crate) struct Visitor {
    pub app: Shared,
    pub who: Actor,
    session: Option<String>,
}

impl Visitor {
    pub fn session(&self) -> Result<&str> {
        self.previous().ok_or_else(ended)
    }

    pub fn previous(&self) -> Option<&str> {
        self.session.as_deref()
    }
}

impl FromRequestParts<Shared> for Visitor {
    type Rejection = Fault;

    async fn from_request_parts(
        parts: &mut Parts,
        app: &Shared,
    ) -> std::result::Result<Self, Fault> {
        let req = Req::current().ok_or_else(|| Error::internal("request context missing"))?;
        let session = cookie(&parts.headers, name(app)).filter(|token| {
            let plain = |b: u8| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_');
            (40..=128).contains(&token.len()) && token.bytes().all(plain)
        });
        Ok(Self {
            app: app.clone(),
            who: Actor::public(&req.trace),
            session: session.map(Into::into),
        })
    }
}

fn secure(app: &App) -> bool {
    app.cfg.origin.scheme() == "https"
}

/// Browsers only accept the strict name over https, which a single computer does not have.
fn name(app: &App) -> &'static str {
    if secure(app) { "__Host-cpdi-share" } else { "cpdi-share" }
}

fn set(app: &App, response: impl IntoResponse, value: &str, seconds: i64) -> Result<Response> {
    let lock = if secure(app) { "; Secure" } else { "" };
    let text =
        format!("{}={value}; Path=/; Max-Age={seconds}; HttpOnly; SameSite=Lax{lock}", name(app));
    let mut response = response.into_response();
    let value = HeaderValue::from_str(&text).map_err(Error::internal)?;
    response.headers_mut().append(header::SET_COOKIE, value);
    Ok(response)
}

/// Leaves a session in the browser until it ends.
pub(crate) fn remember(
    app: &App,
    response: impl IntoResponse,
    session: &Session,
) -> Result<Response> {
    let seconds = (*session.until - *At::now()).num_seconds().max(0);
    set(app, response, &session.token, seconds)
}

pub(crate) fn forget(app: &App, response: impl IntoResponse) -> Result<Response> {
    set(app, response, "", 0)
}
