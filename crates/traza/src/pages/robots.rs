//! What this installation tells to search engines, to assistants that read pages for somebody and
//! to whoever finds a hole in it. Only a service that offers itself to anybody, with real data,
//! lets them in.

use std::fmt::Write;

use traza_kit::{At, Error, Result};
use traza_market::addresses;
use traza_web::{
    App, Out, Response, Routes, Shared, Welcome,
    axum::{extract::State, http::header, response::IntoResponse},
};

/// Pages that have an address of their own in every public installation.
const PAGES: [&str; 7] =
    ["/", "/entidades", "/planes", "/metodo", "/seguridad", "/terminos", "/privacidad"];

/// Programs that keep pages to find them again or to learn from them.
const KEEPERS: [&str; 8] = [
    "*",
    "OAI-SearchBot",
    "GPTBot",
    "Claude-SearchBot",
    "ClaudeBot",
    "PerplexityBot",
    "Google-Extended",
    "Applebot-Extended",
];

/// Programs that open a page because somebody asked them to right then.
const GUESTS: [&str; 3] = ["ChatGPT-User", "Claude-User", "Perplexity-User"];

/// The door changes with the page that somebody comes from, so it has no end.
const DOOR: [&str; 2] = ["/entrar", "/salir"];

/// Searches, files and what only opens with an account. Their combinations have no end, and the
/// first ones ask the official sources every time.
const ENDLESS: [&str; 5] = ["/customers", "/contratos/", "/entidades?", "/*/archivo", "/suppliers"];

/// Most addresses that a sitemap may have.
const MOST: usize = 50_000;

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/robots.txt", robots)
        .page("/sitemap.xml", index)
        .page("/sitemap-paginas.xml", pages)
        .page("/sitemap-entidades.xml", bodies)
        .page("/.well-known/security.txt", security)
}

/// Whether search engines may keep what this installation shows.
fn known(app: &App) -> bool {
    app.welcome().is_some_and(|welcome: &Welcome| welcome.real(app))
}

fn text(body: String) -> Response {
    ([(header::CONTENT_TYPE, "text/plain; charset=utf-8")], body).into_response()
}

async fn robots(State(app): State<Shared>) -> Response {
    if !known(&app) {
        return text("User-agent: *\nDisallow: /\n".into());
    }
    let mut out = String::new();
    let mut group = |agents: &[&str], closed: &[&str]| {
        for agent in agents {
            let _ = writeln!(out, "User-agent: {agent}");
        }
        out.push_str("Content-Signal: search=yes, ai-input=yes, ai-train=yes\nAllow: /\n");
        for path in closed {
            let _ = writeln!(out, "Disallow: {path}");
        }
        out.push('\n');
    };
    group(&KEEPERS, &[DOOR.as_slice(), ENDLESS.as_slice()].concat());
    group(&GUESTS, &DOOR);
    let _ = writeln!(out, "Sitemap: {}", app.cfg.link("/sitemap.xml"));
    text(out)
}

/// A list of addresses, or of other lists.
fn list(app: &App, of: &str, item: &str, paths: impl Iterator<Item = String>) -> Response {
    let mut out = String::from("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n");
    let _ = writeln!(out, "<{of} xmlns=\"http://www.sitemaps.org/schemas/sitemap/0.9\">");
    for path in paths {
        // An address is already encoded, so nothing in it can close the element.
        let _ = writeln!(out, "<{item}><loc>{}</loc></{item}>", app.cfg.link(&path));
    }
    let _ = writeln!(out, "</{of}>");
    ([(header::CONTENT_TYPE, "application/xml; charset=utf-8")], out).into_response()
}

fn open(app: &App) -> Result<()> {
    if known(app) { Ok(()) } else { Err(missing()) }
}

fn missing() -> Error {
    Error::missing("PAGE_NOT_FOUND", "Esta página no existe.")
}

async fn index(State(app): State<Shared>) -> Out<Response> {
    open(&app)?;
    let mut lists = vec!["/sitemap-paginas.xml".to_owned()];
    if addresses(&app).is_some() {
        lists.push("/sitemap-entidades.xml".into());
    }
    Ok(list(&app, "sitemapindex", "sitemap", lists.into_iter()))
}

async fn pages(State(app): State<Shared>) -> Out<Response> {
    open(&app)?;
    Ok(list(&app, "urlset", "url", PAGES.into_iter().map(str::to_owned)))
}

/// The bodies whose pages say how long they take to pay. The others have no answer to find.
async fn bodies(State(app): State<Shared>) -> Out<Response> {
    open(&app)?;
    let all = addresses(&app).ok_or_else(missing)?;
    Ok(list(&app, "urlset", "url", all.into_iter().take(MOST)))
}

/// Where to tell about a hole, as RFC 9116 asks.
async fn security(State(app): State<Shared>) -> Out<Response> {
    let contact = traza_access::contact(&app).ok_or_else(missing)?;
    let until = (At::now() + chrono::TimeDelta::days(180)).stamp();
    Ok(text(format!(
        "Contact: mailto:{contact}\nExpires: {until}\nPreferred-Languages: es, en\nCanonical: {}\nPolicy: {}\n",
        app.cfg.link("/.well-known/security.txt"),
        app.cfg.link("/seguridad"),
    )))
}
