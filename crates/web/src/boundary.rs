//! Everything that happens to a request before and after its handler.

use std::{
    collections::BTreeSet,
    net::{IpAddr, SocketAddr},
    panic::AssertUnwindSafe,
    sync::Arc,
    time::{Duration, Instant},
};

use axum::{
    Router,
    extract::{ConnectInfo, DefaultBodyLimit, MatchedPath, Request, State},
    middleware::{Next, from_fn_with_state},
    response::{IntoResponse, Response},
    routing::get,
};
use futures::FutureExt;
use http::{HeaderMap, HeaderValue, Method, StatusCode, header, request::Parts};
use tokio::{net::TcpListener, sync::Semaphore};
use tower_http::compression::{
    CompressionLayer,
    predicate::{DefaultPredicate, NotForContentType, Predicate},
};
use traza_kit::{Error, Identifier, Kind, Result};

use crate::{
    Fault, Flash, MCP, Req, Routes, Shared, Via, assets, failures, flash, jobs,
    limits::SlidingWindow, routes::Served, ui,
};

/// Largest JSON or form body. Upload routes set their own.
const BODY_LIMIT: usize = 1_100_000;

/// `form-action` goes last, so that [`forms_to`] can add a site to it.
const CONTENT_SECURITY: &str = "default-src 'none'; script-src 'self'; style-src 'self'; \
style-src-attr 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; \
worker-src 'self' blob:; manifest-src 'self'; base-uri 'none'; frame-ancestors 'none'; \
form-action 'self' https://accounts.google.com https://polar.sh https://*.polar.sh";

/// Admission limits of a hosted installation.
struct Admission {
    requests: SlidingWindow,
    /// Small reads that every open tab repeats.
    bootstrap: SlidingWindow,
    /// Answers from the local index, which never reach a public source.
    index: SlidingWindow,
    tiles: SlidingWindow,
    /// Requests with a key. Many people share the address that their assistant asks from, so
    /// each key has a limit of its own.
    programs: SlidingWindow,
    slots: Semaphore,
}

#[derive(Clone)]
struct Edge {
    app: Shared,
    admission: Arc<Admission>,
    /// Routes that programs of any site may ask. See [`Routes::anywhere`].
    anywhere: Arc<BTreeSet<String>>,
    /// Whether this server sits directly behind Cloudflare so `CF-Connecting-IP` is authoritative.
    trust_cloudflare: bool,
}

/// Answers requests until `stop` resolves.
pub async fn serve(
    app: Shared,
    routes: Routes,
    listener: TcpListener,
    stop: impl Future<Output = ()> + Send + 'static,
) -> Result<()> {
    let Served { router, operations, paths, anywhere } = routes.served();
    let edge = Edge {
        app: app.clone(),
        // On a computer where nobody signs in, being on it is the only proof there is. A page of
        // another site must not borrow it.
        anywhere: Arc::new(if app.cfg.local() { BTreeSet::new() } else { anywhere }),
        trust_cloudflare: std::env::var("TRAZA_TRUST_CLOUDFLARE_HEADER")
            .is_ok_and(|value| matches!(value.trim(), "1" | "true")),
        admission: Arc::new(Admission {
            requests: SlidingWindow::per_minute(240),
            bootstrap: SlidingWindow::per_minute(240),
            index: SlidingWindow::per_minute(1200),
            tiles: SlidingWindow::per_minute(2400),
            programs: SlidingWindow::per_minute(2400),
            slots: Semaphore::new(64),
        }),
    };
    let _jobs = jobs::start(&app);
    let router: Router = router
        .route("/a/{hash}/{*name}", get(assets::serve))
        .route("/icono.svg", get(async || assets::fixed("icon.svg")))
        .route("/site.webmanifest", get(async || assets::fixed("site.webmanifest")))
        .fallback(async || {
            Fault(Error::missing("NOT_FOUND", "Esa página no existe o cambió de dirección."))
        })
        .method_not_allowed_fallback(async || {
            Fault(Error::missing("NOT_FOUND", "Esa acción no existe en esta dirección."))
        })
        .layer(DefaultBodyLimit::max(BODY_LIMIT))
        .with_state(app.clone());
    app.within.open(router.clone(), paths, operations)?;
    // A file that is already compressed only wastes time.
    let worth = DefaultPredicate::new()
        .and(NotForContentType::const_new("application/zip"))
        .and(NotForContentType::const_new("application/pdf"))
        .and(NotForContentType::const_new("application/vnd.openxmlformats"));
    let router = router
        .layer(from_fn_with_state(edge, boundary))
        .layer(CompressionLayer::new().compress_when(worth));
    let served = axum::serve(listener, router.into_make_service_with_connect_info::<SocketAddr>())
        .with_graceful_shutdown(stop)
        .await;
    app.within.close();
    Ok(served?)
}

async fn boundary(
    State(edge): State<Edge>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    request: Request,
    next: Next,
) -> Response {
    let started = Instant::now();
    let (mut parts, body) = request.into_parts();
    let trace = trace(&parts.headers);
    let path = parts.uri.path().to_owned();
    let method = parts.method.clone();
    let asset = path.starts_with("/a/");
    let route = parts.extensions.get::<MatchedPath>().cloned();
    let route = route.as_ref().map(MatchedPath::as_str);
    let anywhere = route.is_some_and(|route| edge.anywhere.contains(route));
    if anywhere {
        parts.headers.remove(header::COOKIE);
    }
    let asked = Asked { form: parts.headers.contains_key("x-traza"), keyed: keyed(&parts) };

    let mut context = Req {
        app: edge.app.clone(),
        trace: trace.clone(),
        visitor: visitor(peer.ip(), &parts.headers, edge.trust_cloudflare),
        method: method.clone(),
        path: path.clone(),
        query: parts.uri.query().unwrap_or_default().to_owned(),
        viewer: None,
        flash: None,
        paper: false,
        fields: Default::default(),
    };
    let admitted =
        if asset { Ok(None) } else { admit(&edge, &parts, &mut context, anywhere).await };
    let context = Arc::new(context);
    let had_flash = context.flash.is_some();

    let mut response = context
        .clone()
        .scope(async {
            let response = match admitted {
                Err(error) => Fault(error).into_response(),
                Ok(_) if anywhere && method == Method::OPTIONS => {
                    StatusCode::NO_CONTENT.into_response()
                }
                Ok(_slot) => {
                    let request = Request::from_parts(parts, body);
                    AssertUnwindSafe(next.run(request)).catch_unwind().await.unwrap_or_else(|_| {
                        Fault(Error::internal("handler panicked")).into_response()
                    })
                }
            };
            failures::report(&context, route, &response);
            render_fault(response, &context, asked)
        })
        .await;

    // Forms sent by script receive the destination instead of a redirect they cannot read.
    if asked.form && response.status().is_redirection() {
        if let Some(location) = response.headers_mut().remove(header::LOCATION) {
            response.headers_mut().insert("x-location", location);
        }
        *response.status_mut() = StatusCode::NO_CONTENT;
    } else if had_flash && method == Method::GET && is_page(&response) {
        response.headers_mut().append(
            header::SET_COOKIE,
            HeaderValue::from_static("traza-flash=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"),
        );
    }
    if anywhere {
        for (name, value) in ANYWHERE {
            response.headers_mut().insert(name, HeaderValue::from_static(value));
        }
    }
    protect(&mut response, &edge.app, &trace);
    let programmed = context.viewer.as_ref().filter(|viewer| viewer.via == Via::Bearer);
    if let Some(viewer) = programmed
        && let Some(did) = route.and_then(|route| edge.app.within.operation(&method, route))
    {
        edge.app.hears(viewer, did, response.status().as_u16());
    }
    if !asset {
        tracing::info!(
            %method,
            path,
            status = response.status().as_u16(),
            millis = started.elapsed().as_millis() as u64,
            trace,
            "request"
        );
    }
    response
}

/// What the browser of somebody at another site needs to let its page ask and read.
const ANYWHERE: [(&str, &str); 5] = [
    ("access-control-allow-origin", "*"),
    ("access-control-allow-methods", "GET, POST, OPTIONS"),
    (
        "access-control-allow-headers",
        "authorization, content-type, accept, mcp-protocol-version, mcp-method, mcp-name, \
         mcp-session-id, last-event-id",
    ),
    ("access-control-expose-headers", "www-authenticate, retry-after, x-trace-id"),
    ("access-control-max-age", "86400"),
];

/// How a request came, for an answer that whoever sent it understands.
#[derive(Clone, Copy)]
struct Asked {
    /// The script of a page sent it.
    form: bool,
    /// It brought a key.
    keyed: bool,
}

fn keyed(parts: &Parts) -> bool {
    let sent = parts.headers.get(header::AUTHORIZATION).and_then(|value| value.as_bytes().get(..7));
    sent.is_some_and(|scheme| scheme.eq_ignore_ascii_case(b"bearer "))
}

/// Origin, rate, identity and subscription checks, in that order.
async fn admit<'a>(
    edge: &'a Edge,
    parts: &Parts,
    context: &mut Req,
    anywhere: bool,
) -> Result<Option<tokio::sync::SemaphorePermit<'a>>> {
    let app = &edge.app;
    own_name(app, parts)?;
    if !anywhere {
        same_site(app, parts)?;
    }
    let mut slot = None;
    if !app.cfg.local() {
        rate(&edge.admission, parts, &context.visitor)?;
        let wait = Duration::from_millis(if parts.method == Method::GET { 4000 } else { 500 });
        let permit = tokio::time::timeout(wait, edge.admission.slots.acquire()).await;
        slot = Some(permit.ok().and_then(std::result::Result::ok).ok_or_else(|| {
            Error::unavailable("CONCURRENCY_LIMITED", "Hay muchas solicitudes. Intenta de nuevo.")
        })?);
    }
    context.flash = Flash::read(&parts.headers);
    context.viewer = match app.identify(parts, &context.trace) {
        // Whoever tries keys that do not exist runs out of tries like any other visitor.
        Err(error) if keyed(parts) && !app.cfg.local() => {
            edge.admission.requests.check(&context.visitor)?;
            return Err(error);
        }
        viewer => viewer?,
    };
    if let Some(viewer) = &context.viewer {
        if !parts.method.is_safe() {
            app.admits(viewer, &context.path)?;
        }
        if viewer.via == Via::Bearer {
            app.counts(viewer, &context.path)?;
        }
    }
    Ok(slot)
}

fn text(parts: &Parts, name: header::HeaderName) -> Option<&str> {
    parts.headers.get(name).and_then(|value| value.to_str().ok())
}

/// The name that a request gives to this server.
fn host(parts: &Parts) -> Option<&str> {
    text(parts, header::HOST).or_else(|| parts.uri.authority().map(|host| host.as_str()))
}

/// Refuses names that do not belong to this server.
fn own_name(app: &Shared, parts: &Parts) -> Result<()> {
    let name = host(parts).map(host_name).unwrap_or_default();
    let known = if app.cfg.local() {
        matches!(name, "localhost" | "127.0.0.1" | "[::1]")
    } else {
        app.cfg.origin.host_str() == Some(name) || parts.uri.path().starts_with("/health/")
    };
    if known {
        return Ok(());
    }
    Err(Error::forbidden("HOST_NOT_ALLOWED", "Abre Traza desde su propia dirección."))
}

/// Refuses changes started by another site.
fn same_site(app: &Shared, parts: &Parts) -> Result<()> {
    if parts.method.is_safe() {
        return Ok(());
    }
    let site = parts.headers.get("sec-fetch-site").and_then(|value| value.to_str().ok());
    let allowed = match (site, text(parts, header::ORIGIN)) {
        (Some(site), _) => matches!(site, "same-origin" | "none"),
        // Another program on the same machine is another site, so the port counts too.
        (None, Some(origin)) => url::Url::parse(origin).is_ok_and(|origin| {
            let own = format!("{}://{}", origin.scheme(), host(parts).unwrap_or_default());
            origin.origin() == app.cfg.origin.origin()
                || app.cfg.local()
                    && url::Url::parse(&own).is_ok_and(|own| own.origin() == origin.origin())
        }),
        // Not a browser: a command line client or a provider's webhook.
        (None, None) => {
            flash::SESSION_COOKIES.iter().all(|name| flash::cookie(&parts.headers, name).is_none())
        }
    };
    if allowed {
        return Ok(());
    }
    Err(Error::forbidden("ORIGIN_NOT_ALLOWED", "Esta acción solo se puede hacer desde Traza."))
}

fn host_name(host: &str) -> &str {
    if host.starts_with('[') {
        host.split_inclusive(']').next().unwrap_or(host)
    } else {
        host.split(':').next().unwrap_or(host)
    }
}

fn rate(admission: &Admission, parts: &Parts, visitor: &str) -> Result<()> {
    let path = parts.uri.path();
    let get = parts.method == Method::GET;
    let bootstrap = matches!(
        path,
        "/health/ready"
            | "/v1/auth/plan"
            | "/v1/auth/config"
            | "/v1/auth/session"
            | "/v1/billing/status"
    );
    if keyed(parts) {
        admission.programs.check(visitor)
    } else if get && bootstrap {
        admission.bootstrap.check(&format!("{visitor}|{path}"))
    } else if get && path.contains("/tiles/") {
        admission.tiles.check(visitor)
    } else if get && matches!(path, "/v1/buyer-preview" | "/search/opciones") {
        admission.index.check(visitor)
    } else {
        admission.requests.check(visitor)
    }
}

const MAX_FORWARDED_FOR_BYTES: usize = 2048;
const MAX_FORWARDED_HOPS: usize = 32;

/// Whether a peer or forwarded hop is a private/loopback/ULA/CGNAT proxy we control.
fn trusted_proxy(ip: IpAddr) -> bool {
    match ip.to_canonical() {
        IpAddr::V4(ip) => {
            let [a, b, ..] = ip.octets();
            ip.is_loopback() || ip.is_private() || (a == 100 && (64..128).contains(&b))
        }
        IpAddr::V6(ip) => ip.is_loopback() || ip.is_unique_local(),
    }
}

/// Parses a single IP header value without comma splitting (e.g. `CF-Connecting-IP`).
fn single_ip(headers: &HeaderMap, name: &str) -> Option<IpAddr> {
    let mut values = headers.get_all(name).iter();
    let value = values.next()?.to_str().ok()?.trim();
    if values.next().is_some() {
        return None;
    }
    value.parse::<IpAddr>().ok().map(|ip| ip.to_canonical())
}

/// Walks `X-Forwarded-For` from nearest to farthest proxy, stopping at the first untrusted hop.
fn forwarded_visitor(peer: IpAddr, headers: &HeaderMap) -> IpAddr {
    let mut entry = peer;
    let mut hops = 0usize;
    let mut bytes = 0usize;
    for value in headers.get_all("x-forwarded-for").iter().rev() {
        for part in value.as_bytes().rsplit(|&b| b == b',') {
            bytes = bytes.saturating_add(part.len());
            hops += 1;
            if bytes > MAX_FORWARDED_FOR_BYTES || hops > MAX_FORWARDED_HOPS {
                return entry;
            }
            let Ok(text) = std::str::from_utf8(part) else { return entry };
            let Ok(hop) = text.trim().parse::<IpAddr>().map(|ip| ip.to_canonical()) else {
                return entry;
            };
            if !trusted_proxy(hop) {
                return hop;
            }
            entry = hop;
        }
    }
    entry
}

/// Address that counts for limits. Only a private peer, our own proxy, may name another one.
fn visitor(peer: IpAddr, headers: &HeaderMap, trust_cloudflare: bool) -> String {
    let peer = peer.to_canonical();
    let address = if !trusted_proxy(peer) {
        peer
    } else if trust_cloudflare {
        single_ip(headers, "cf-connecting-ip").unwrap_or_else(|| forwarded_visitor(peer, headers))
    } else {
        forwarded_visitor(peer, headers)
    };
    match address.to_canonical() {
        IpAddr::V4(ip) => ip.to_string(),
        // One person usually holds a whole /64.
        IpAddr::V6(ip) => ip.segments()[..4].iter().map(|part| format!("{part:x}:")).collect(),
    }
}

fn trace(headers: &HeaderMap) -> String {
    headers
        .get("x-trace-id")
        .and_then(|value| value.to_str().ok())
        .and_then(|value| Identifier::new(value).ok())
        .map_or_else(|| format!("trace-{}", uuid::Uuid::new_v4()), Identifier::into_string)
}

/// Gives a failed response its body: JSON for programs, a page for people.
fn render_fault(response: Response, req: &Req, asked: Asked) -> Response {
    let Some(Fault(error)) = response.extensions().get::<Fault>().cloned() else { return response };
    if error.kind() == Kind::Internal {
        tracing::error!(trace = req.trace, path = req.path, %error, "internal error");
    } else {
        tracing::debug!(trace = req.trace, path = req.path, %error, "refused");
    }
    let status = response.status();
    let mut rendered = if asked.form || Req::is_api(&req.path) {
        (status, axum::Json(error.envelope(&req.trace))).into_response()
    } else if error.kind() == Kind::Unauthorized && req.viewer.is_none() {
        // The destination of a form is not a page anyone can come back to.
        let back = if req.method.is_safe() { req.here() } else { "/".to_owned() };
        crate::redirect(ui::link_with("/entrar", "volver", &back))
    } else {
        (status, ui::fault_page(&error, &req.trace)).into_response()
    };
    if let Some(seconds) = error.detail("retry_after_seconds").and_then(serde_json::Value::as_u64) {
        rendered.headers_mut().insert(header::RETRY_AFTER, seconds.into());
    }
    if let Some(challenge) = challenge(&error, req, asked) {
        rendered.headers_mut().insert(header::WWW_AUTHENTICATE, challenge);
    }
    rendered.headers_mut().insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    rendered
}

/// Tells a program where it can learn to ask for a key, or for one that may also save.
fn challenge(error: &Error, req: &Req, asked: Asked) -> Option<HeaderValue> {
    if req.app.cfg.local() || !Req::is_api(&req.path) {
        return None;
    }
    let through = req.viewer.as_ref().and_then(|viewer| viewer.through.as_ref());
    let why = match error.kind() {
        Kind::Unauthorized if asked.keyed => "error=\"invalid_token\", ",
        Kind::Unauthorized => "",
        Kind::Forbidden if through.is_some_and(|through| through.reads) => {
            "error=\"insufficient_scope\", "
        }
        _ => return None,
    };
    let about = if req.path == MCP { MCP } else { "" };
    let about = req.app.cfg.link(&format!("/.well-known/oauth-protected-resource{about}"));
    let scope = "read write offline_access";
    let text = format!("Bearer {why}resource_metadata=\"{about}\", scope=\"{scope}\"");
    HeaderValue::from_str(&text).ok()
}

/// Lets the forms of one page end at another site, such as a sign-in provider of this
/// installation or a program that somebody connects.
pub fn forms_to(mut response: Response, site: &url::Url) -> Response {
    let origin = site.origin();
    let place = if origin.is_tuple() {
        origin.ascii_serialization()
    } else {
        // A program of the computer has an address like `cursor://`, which belongs to no site.
        format!("{}:", site.scheme())
    };
    let policy = format!("{CONTENT_SECURITY} {place}");
    if let Ok(value) = HeaderValue::from_str(&policy) {
        response.headers_mut().insert(header::CONTENT_SECURITY_POLICY, value);
    }
    response
}

fn is_page(response: &Response) -> bool {
    response
        .headers()
        .get(header::CONTENT_TYPE)
        .is_some_and(|value| value.as_bytes().starts_with(b"text/html"))
}

fn protect(response: &mut Response, app: &Shared, trace: &str) {
    let page = is_page(response);
    let headers = response.headers_mut();
    let mut set = |name: &'static str, value: &'static str| {
        headers.entry(name).or_insert(HeaderValue::from_static(value));
    };
    set("x-content-type-options", "nosniff");
    set("referrer-policy", "same-origin");
    set("permissions-policy", "geolocation=(), microphone=(), camera=()");
    set("cross-origin-opener-policy", "same-origin");
    set("cache-control", "no-store, private");
    if page {
        set("content-security-policy", CONTENT_SECURITY);
        set("x-frame-options", "DENY");
    }
    if app.cfg.origin.scheme() == "https" {
        set("strict-transport-security", "max-age=31536000");
    }
    if let Ok(value) = HeaderValue::from_str(trace) {
        headers.insert("x-trace-id", value);
    }
}
