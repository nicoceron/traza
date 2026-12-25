//! Someone from outside, known only by the cookie that opening their link left.

use axum::extract::FromRequestParts;
use http::{HeaderMap, HeaderValue, header, request::Parts};
use traza_db::Actor;
use traza_kit::{At, Error, Result};
use traza_web::{
    App, Fault, Req, Response, Shared,
    axum::{self, response::IntoResponse},
    cookie,
};

use crate::{
    portal::{self, PortalView},
    session::{self, Session},
};

/// The visitor of a request. Whoever is signed in to the workspace on the same browser does not
/// matter here: a link never gains or loses anything from it.
pub(crate) struct Visitor {
    pub app: Shared,
    pub who: Actor,
    /// The page sent this with its script, which shows any problem in place.
    pub scripted: bool,
    session: Option<String>,
}

pub(crate) fn scripted(headers: &HeaderMap) -> bool {
    headers.contains_key("x-traza")
}

impl Visitor {
    pub fn session(&self) -> Result<&str> {
        self.session.as_deref().ok_or_else(session::ended)
    }

    pub fn previous(&self) -> Option<&str> {
        self.session.as_deref()
    }

    /// Everything the open session may see.
    pub fn look(&self) -> Result<PortalView> {
        let session = self.session()?;
        self.app.db.read(&self.who, |tx| portal::look(tx, session, self.antivirus()))
    }

    pub fn antivirus(&self) -> bool {
        self.app.get::<crate::Records>().antivirus.is_some()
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
            scripted: scripted(&parts.headers),
            session: session.map(Into::into),
        })
    }
}

fn secure(app: &App) -> bool {
    app.cfg.origin.scheme() == "https"
}

/// Browsers only accept the strict name over https, which a single computer does not have.
fn name(app: &App) -> &'static str {
    if secure(app) { "__Host-cpdi-submit" } else { "cpdi-submit" }
}

fn set(app: &App, response: impl IntoResponse, value: &str, seconds: i64) -> Result<Response> {
    let lock = if secure(app) { "; Secure" } else { "" };
    let text = format!(
        "{}={value}; Path=/; Max-Age={seconds}; HttpOnly; SameSite=Strict{lock}",
        name(app)
    );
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
