//! The addresses that programs use to connect, as OAuth 2.1 has them. What they answer is for
//! whoever writes the program, so it is in English like the rest of the public contract.

use std::collections::HashMap;

use base64::{Engine, engine::general_purpose::STANDARD};
use http::{HeaderMap, HeaderValue, StatusCode, header};
use serde_json::{Value, json};
use traza_db::Actor;
use traza_kit::{At, Error, Kind};
use traza_web::{
    App, Fault, MCP, Out, Page, Req, Response, Routes, Shared,
    axum::{
        Json,
        body::Bytes,
        extract::State,
        response::IntoResponse,
        routing::{get, post},
    },
    html, redirect,
    ui::{self, Section},
};
use url::Url;

use super::{
    ask::{self, Asked, Sent},
    client::{self, Client, Described},
    token::{self, SECONDS, Tokens},
};
use crate::api::trace;

const SCOPES: [&str; 3] = ["read", "write", "offline_access"];

pub(crate) fn routes() -> Routes {
    Routes::new()
        .page("/oauth/authorize", authorize)
        .anywhere("/oauth/token", post(token))
        .anywhere("/oauth/revoke", post(revoke))
        .anywhere("/oauth/register", post(register))
        .anywhere("/.well-known/oauth-authorization-server", get(server))
        .anywhere("/.well-known/openid-configuration", get(server))
        .anywhere("/.well-known/oauth-protected-resource", get(resource))
        .anywhere("/.well-known/oauth-protected-resource/mcp", get(resource))
}

/// Why something was refused, with the code that the protocol has for it.
#[derive(Debug)]
pub(super) struct Refusal {
    status: StatusCode,
    code: &'static str,
    /// Only plain letters fit here.
    about: String,
    wait: Option<u64>,
}

impl Refusal {
    fn new(status: StatusCode, code: &'static str, about: impl Into<String>) -> Self {
        Self { status, code, about: about.into(), wait: None }
    }

    fn request(about: &str) -> Self {
        Self::new(StatusCode::BAD_REQUEST, "invalid_request", about)
    }

    fn client() -> Self {
        let about = "The client is not registered or its secret is wrong.";
        Self::new(StatusCode::UNAUTHORIZED, "invalid_client", about)
    }

    pub fn grant(about: &str) -> Self {
        Self::new(StatusCode::BAD_REQUEST, "invalid_grant", about)
    }

    pub fn metadata(about: &str) -> Self {
        Self::new(StatusCode::BAD_REQUEST, "invalid_client_metadata", about)
    }

    pub fn redirect(about: &str) -> Self {
        Self::new(StatusCode::BAD_REQUEST, "invalid_redirect_uri", about)
    }
}

impl From<Error> for Refusal {
    fn from(error: Error) -> Self {
        let later = |status| Self::new(status, "temporarily_unavailable", "Try again later.");
        match error.kind() {
            Kind::RateLimited => {
                let wait = error.detail("retry_after_seconds").and_then(Value::as_u64);
                Self { wait, ..later(StatusCode::TOO_MANY_REQUESTS) }
            }
            Kind::Unavailable => later(StatusCode::SERVICE_UNAVAILABLE),
            _ => {
                tracing::error!(%error, "a program could not connect");
                let about = "Something failed in the server.";
                Self::new(StatusCode::INTERNAL_SERVER_ERROR, "server_error", about)
            }
        }
    }
}

impl IntoResponse for Refusal {
    fn into_response(self) -> Response {
        let body = json!({"error": self.code, "error_description": self.about});
        let mut response = (self.status, Json(body)).into_response();
        let headers = response.headers_mut();
        if self.status == StatusCode::UNAUTHORIZED {
            let basic = HeaderValue::from_static("Basic realm=\"Traza\"");
            headers.insert(header::WWW_AUTHENTICATE, basic);
        }
        if let Some(wait) = self.wait {
            headers.insert(header::RETRY_AFTER, wait.into());
        }
        response
    }
}

type Answer = Result<Response, Refusal>;

/// Where nobody signs in there is nothing to connect to: programs of the computer just ask.
fn accounts(app: &App) -> Result<(), Error> {
    if app.cfg.local() {
        return Err(Error::missing(
            "NOT_FOUND",
            "Aquí los programas no necesitan permiso, porque Traza solo responde a este computador.",
        ));
    }
    Ok(())
}

/// The fields of a form, or `None` when one comes twice, which the protocol does not allow.
fn fields(text: &[u8]) -> Option<HashMap<String, String>> {
    let mut fields = HashMap::new();
    for (name, value) in url::form_urlencoded::parse(text) {
        if fields.insert(name.into_owned(), value.into_owned()).is_some() {
            return None;
        }
    }
    fields.retain(|_, value| !value.is_empty());
    Some(fields)
}

/// Whether a program means this installation. Some send only its site.
fn own(app: &App, resource: Option<&str>) -> bool {
    let Some(resource) = resource else { return true };
    let Ok(url) = Url::parse(resource) else { return false };
    let path = url.path().trim_end_matches('/');
    url.origin() == app.cfg.origin.origin() && matches!(path, "" | MCP | "/v1")
}

/// Where a program sends the person who wants to connect it. What is wrong with the program
/// itself is told here, because its address is not one to send anybody to.
async fn authorize(State(app): State<Shared>) -> Out<Response> {
    accounts(&app)?;
    let req = Req::current().ok_or_else(|| Error::internal("no request"))?;
    let Some(mut sent) = fields(req.query.as_bytes()) else {
        return Ok(stop("El programa mandó dos veces el mismo dato."));
    };
    let mut take = |name: &str| sent.remove(name);
    let Some(id) = take("client_id") else {
        return Ok(stop("El programa no dijo quién es."));
    };
    let Some(client) = client::find(&app, &id, &req.visitor).await? else {
        return Ok(stop("Traza no conoce a este programa, o no pudo leer quién es."));
    };
    let sent_redirect = take("redirect_uri");
    let Some(back) = client.returns(sent_redirect.as_deref()) else {
        return Ok(stop("El programa pidió la respuesta en una dirección que no es suya."));
    };
    let state = take("state");
    let refuse = |code: &str, about: &str| {
        let said = [("error", code), ("error_description", about)];
        redirect(ask::answer(&app, &back, state.as_deref(), &said))
    };
    if take("response_type").as_deref() != Some("code") {
        return Ok(refuse("unsupported_response_type", "Use response_type=code."));
    }
    if !own(&app, take("resource").as_deref()) {
        return Ok(refuse("invalid_target", "The resource is not of this server."));
    }
    let asked = Asked::read(Sent {
        back: back.clone(),
        sent_redirect,
        state: state.clone(),
        challenge: take("code_challenge"),
        method: take("code_challenge_method"),
        scope: take("scope"),
    });
    let Some(asked) = asked else {
        return Ok(refuse("invalid_request", "Send a code_challenge with the method S256."));
    };
    let token = app.db.write(&Actor::public(&req.trace), |tx| ask::begin(tx, &client, &asked))?;
    Ok(redirect(format!("{}?solicitud={token}", ask::CONSENT)))
}

/// Tells a person that a program cannot be connected.
fn stop(why: &str) -> Response {
    let page = Page::new("Este programa no se puede conectar", Section::None)
        .plain()
        .status(StatusCode::BAD_REQUEST)
        .lead(why.to_owned())
        .body(html! {
            div.stack.narrow {
                p { "No le diste acceso a nada. Vuelve al programa e intenta conectarlo otra vez. Si sigue igual, avísale a quien lo hizo." }
                div.row { (ui::btn("/", "Ir a Traza")) }
            }
        });
    page.into_response()
}

/// The program behind a request for keys. It says who it is in the header or among the fields.
fn asking(
    app: &App,
    headers: &HeaderMap,
    sent: &HashMap<String, String>,
) -> Result<Client, Refusal> {
    let header = headers.get(header::AUTHORIZATION).and_then(|value| value.to_str().ok());
    let basic = header.and_then(|text| text.split_once(' '));
    let basic = basic.filter(|(scheme, _)| scheme.eq_ignore_ascii_case("basic"));
    let basic = basic.and_then(|(_, text)| {
        let text = String::from_utf8(STANDARD.decode(text.trim()).ok()?).ok()?;
        let (id, secret) = text.split_once(':')?;
        // Both travel written as in a form.
        let plain = |text: &str| {
            let pairs = format!("a={text}");
            url::form_urlencoded::parse(pairs.as_bytes())
                .next()
                .map(|(_, value)| value.into_owned())
        };
        Some((plain(id)?, plain(secret)?))
    });
    let (id, secret) = match basic {
        Some((id, secret)) => (Some(id), Some(secret)),
        None => (sent.get("client_id").cloned(), sent.get("client_secret").cloned()),
    };
    let id = id.ok_or_else(Refusal::client)?;
    let known = app.db.read(&Actor::public("oauth"), |tx| client::known(tx, &id))?;
    known.filter(|client| client.proves(secret.as_deref())).ok_or_else(Refusal::client)
}

async fn token(State(app): State<Shared>, headers: HeaderMap, body: Bytes) -> Out<Answer> {
    accounts(&app)?;
    Ok(change(&app, &headers, &body))
}

fn change(app: &App, headers: &HeaderMap, body: &[u8]) -> Answer {
    let sent = fields(body).ok_or_else(|| Refusal::request("A parameter came twice."))?;
    let get = |name: &str| sent.get(name).map(String::as_str);
    let need = |name: &str| {
        get(name).ok_or_else(|| Refusal::request(&format!("The parameter {name} is missing.")))
    };
    let kind = need("grant_type")?;
    let client = asking(app, headers, &sent)?;
    if !own(app, get("resource")) {
        let about = "The resource is not of this server.";
        return Err(Refusal::new(StatusCode::BAD_REQUEST, "invalid_target", about));
    }
    let nobody = Actor::public(&trace());
    let tokens = match kind {
        "authorization_code" => {
            let (code, verifier) = (need("code")?, need("code_verifier")?);
            let back = get("redirect_uri");
            app.db.write(&nobody, |tx| token::first(tx, &client, code, back, verifier))??
        }
        "refresh_token" => {
            let old = need("refresh_token")?;
            app.db.write(&nobody, |tx| token::renew(tx, &client, old))??
        }
        _ => {
            let about = "Use authorization_code or refresh_token.";
            return Err(Refusal::new(StatusCode::BAD_REQUEST, "unsupported_grant_type", about));
        }
    };
    Ok(Json(granted(&tokens)).into_response())
}

fn granted(tokens: &Tokens) -> Value {
    json!({
        "access_token": tokens.access,
        "token_type": "Bearer",
        "expires_in": SECONDS,
        "refresh_token": tokens.refresh,
        "scope": if tokens.writes { "read write offline_access" } else { "read offline_access" },
    })
}

async fn revoke(State(app): State<Shared>, headers: HeaderMap, body: Bytes) -> Out<Answer> {
    accounts(&app)?;
    Ok(give_back(&app, &headers, &body))
}

/// A key that does not exist is as good as one that was given back.
fn give_back(app: &App, headers: &HeaderMap, body: &[u8]) -> Answer {
    let sent = fields(body).ok_or_else(|| Refusal::request("A parameter came twice."))?;
    let old = sent.get("token").ok_or_else(|| Refusal::request("The token is missing."))?;
    let named = sent.contains_key("client_id") || headers.contains_key(header::AUTHORIZATION);
    let client = if named { Some(asking(app, headers, &sent)?) } else { None };
    app.db.write(&Actor::public(&trace()), |tx| token::give_back(tx, client.as_ref(), old))?;
    Ok(Json(json!({})).into_response())
}

async fn register(State(app): State<Shared>, body: Bytes) -> Out<Answer> {
    accounts(&app)?;
    let visitor = Req::current().map(|req| req.visitor.clone()).unwrap_or_default();
    Ok(join(&app, &body, &visitor))
}

fn join(app: &App, body: &[u8], visitor: &str) -> Answer {
    let said: Described = serde_json::from_slice(body)
        .map_err(|_| Refusal::metadata("Send a JSON object with redirect_uris."))?;
    let (client, secret) = client::register(app, said, visitor)?;
    let mut answer = json!({
        "client_id": client.id,
        "client_id_issued_at": At::now().timestamp(),
        "client_name": client.name,
        "redirect_uris": client.addresses(),
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": if client.keeps_secret() { "client_secret_basic" } else { "none" },
        "scope": SCOPES.join(" "),
    });
    if let Some(secret) = secret {
        answer["client_secret"] = json!(secret);
        answer["client_secret_expires_at"] = json!(0);
    }
    Ok((StatusCode::CREATED, Json(answer)).into_response())
}

/// A document that changes only with the version of Traza.
fn lasting(body: Value) -> Response {
    let hour = HeaderValue::from_static("public, max-age=3600");
    ([(header::CACHE_CONTROL, hour)], Json(body)).into_response()
}

async fn server(State(app): State<Shared>) -> Result<Response, Fault> {
    accounts(&app)?;
    let link = |path: &str| app.cfg.link(path);
    let methods = json!(["none", "client_secret_post", "client_secret_basic"]);
    Ok(lasting(json!({
        "issuer": link(""),
        "authorization_endpoint": link("/oauth/authorize"),
        "token_endpoint": link("/oauth/token"),
        "registration_endpoint": link("/oauth/register"),
        "revocation_endpoint": link("/oauth/revoke"),
        "code_challenge_methods_supported": ["S256"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "token_endpoint_auth_methods_supported": methods,
        "revocation_endpoint_auth_methods_supported": methods,
        "scopes_supported": SCOPES,
        "client_id_metadata_document_supported": true,
        "authorization_response_iss_parameter_supported": true,
        "service_documentation": link("/desarrolladores"),
    })))
}

/// What a program has to know to ask for its keys, which open the API too.
async fn resource(State(app): State<Shared>) -> Result<Response, Fault> {
    accounts(&app)?;
    Ok(lasting(json!({
        "resource": app.cfg.link(MCP),
        "authorization_servers": [app.cfg.link("")],
        "scopes_supported": SCOPES,
        "bearer_methods_supported": ["header"],
        "resource_name": "Traza",
        "resource_documentation": app.cfg.link("/desarrolladores"),
    })))
}
