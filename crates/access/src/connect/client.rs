//! Programs that somebody may connect. One says who it is by registering here, or by using as its
//! name the address of a document about itself that it publishes.

use std::time::Duration;

use chrono::TimeDelta;
use serde::Deserialize;
use subtle::ConstantTimeEq;
use traza_db::{Actor, Pepper, Tx};
use traza_kit::{At, Result, canonical, sha256};
use traza_web::App;
use url::Url;

use super::{Limits, oauth::Refusal};
use crate::letters::tame;

/// Most bytes of the document of a program.
const DOCUMENT: usize = 64 << 10;
/// Addresses that a program may come back to.
const RETURNS: usize = 20;
/// Longest address that is kept.
const ADDRESS: usize = 2000;
/// How long a document is used without reading it again, whatever its server says.
const FRESH: Duration = Duration::from_secs(24 * 3600);
/// The same when its server says nothing.
const USUAL: Duration = Duration::from_secs(3600);
/// Days that a program without any connection is remembered.
const FORGOTTEN: i64 = 30;

/// Kinds of address that a browser runs or opens by itself, so they are not a program.
const RUN: [&str; 13] = [
    "about",
    "blob",
    "data",
    "file",
    "filesystem",
    "ftp",
    "javascript",
    "mailto",
    "tel",
    "vbscript",
    "view-source",
    "ws",
    "wss",
];

#[derive(Debug, Clone)]
pub(crate) struct Client {
    pub id: String,
    pub name: String,
    /// The site that it says is its own. Nobody checks it.
    pub site: Option<String>,
    returns: Vec<String>,
    secret: Option<String>,
}

/// What a program says about itself.
#[derive(Debug, Deserialize)]
pub(super) struct Described {
    client_id: Option<String>,
    client_name: Option<String>,
    client_uri: Option<String>,
    #[serde(default)]
    redirect_uris: Vec<String>,
    token_endpoint_auth_method: Option<String>,
}

/// Whether an address is of the same computer as the browser. Programs listen there on whatever
/// port is free.
pub(crate) fn here(url: &Url) -> bool {
    url.scheme() == "http" && matches!(url.host_str(), Some("127.0.0.1" | "localhost" | "[::1]"))
}

/// An address that somebody can be sent to with an answer.
fn returnable(text: &str) -> Option<Url> {
    let url = Url::parse(text).ok().filter(|_| text.len() <= ADDRESS)?;
    let clean = url.fragment().is_none() && url.username().is_empty() && url.password().is_none();
    let known = match url.scheme() {
        "https" => true,
        "http" => here(&url),
        // Programs of a computer have a kind of address of their own, such as `cursor://`.
        other => !RUN.contains(&other),
    };
    (clean && known).then_some(url)
}

impl Client {
    fn read(id: String, said: Described, secret: Option<String>) -> Option<Self> {
        let returns = said.redirect_uris;
        if returns.is_empty() || returns.len() > RETURNS {
            return None;
        }
        let first = returns.iter().map(|text| returnable(text)).collect::<Option<Vec<_>>>()?;
        let site = said.client_uri.filter(|text| text.len() <= ADDRESS);
        let site = site.and_then(|text| Url::parse(&text).ok());
        let site = site.filter(|url| matches!(url.scheme(), "http" | "https"));
        let host = |url: &Url| url.host_str().map(str::to_owned);
        let other = site.as_ref().and_then(host).or_else(|| first.first().and_then(host));
        let other = other.unwrap_or_else(|| "Un programa".into());
        let name = said.client_name.unwrap_or_default();
        let name: String = name
            .chars()
            .filter(|c| c.is_ascii_graphic() || c.is_alphanumeric() || *c == ' ')
            .collect();
        Some(Self { id, name: tame(&name, &other), site: site.map(Into::into), returns, secret })
    }

    /// The address where the answer goes, when it is one of its own.
    pub fn returns(&self, wanted: Option<&str>) -> Option<Url> {
        let wanted = match (wanted, self.returns.as_slice()) {
            (Some(wanted), _) => wanted,
            (None, [only]) => only,
            _ => return None,
        };
        let url = returnable(wanted)?;
        let same = |known: &String| {
            known == wanted
                || Url::parse(known).is_ok_and(|known| {
                    let facts = |url: &Url| {
                        let (host, path) =
                            (url.host_str().map(str::to_owned), url.path().to_owned());
                        (host, path, url.query().map(str::to_owned))
                    };
                    here(&known) && here(&url) && facts(&known) == facts(&url)
                })
        };
        self.returns.iter().any(same).then_some(url)
    }

    /// Whether a request comes from the program itself. One that keeps no secret proves it with
    /// each code instead.
    pub(super) fn proves(&self, secret: Option<&str>) -> bool {
        let Some(kept) = &self.secret else { return true };
        secret.is_some_and(|secret| sha256(secret).as_bytes().ct_eq(kept.as_bytes()).into())
    }

    pub(super) fn addresses(&self) -> &[String] {
        &self.returns
    }

    pub(super) fn keeps_secret(&self) -> bool {
        self.secret.is_some()
    }

    fn save(&self, tx: &Tx, fresh: Option<At>) -> Result<()> {
        let now = tx.now();
        tx.run(
            "INSERT INTO oauth_client VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?6)
             ON CONFLICT(client_id) DO UPDATE SET name = ?2, site = ?3, redirects_json = ?4,
                 fresh_until = ?7, used_at = ?6",
            (&self.id, &self.name, &self.site, canonical(&self.returns), &self.secret, now, fresh),
        )?;
        Ok(())
    }
}

/// A program that already said who it is, with the instant until which that can be trusted.
fn stored(tx: &Tx, id: &str) -> Result<Option<(Client, Option<At>)>> {
    let sql = "SELECT name, site, redirects_json, secret_hash, fresh_until FROM oauth_client
               WHERE client_id = ?";
    let found = tx.one(sql, [id], |row| {
        let returns: String = row.get(2)?;
        let client = Client {
            id: id.to_owned(),
            name: row.get(0)?,
            site: row.get(1)?,
            returns: serde_json::from_str(&returns).unwrap_or_default(),
            secret: row.get(3)?,
        };
        Ok((client, row.get(4)?))
    })?;
    Ok(found)
}

pub(super) fn known(tx: &Tx, id: &str) -> Result<Option<Client>> {
    Ok(stored(tx, id)?.map(|(client, _)| client))
}

/// The program behind an identifier. One that is an address is read there again when it is old,
/// and the last description serves while its server does not answer.
pub(super) async fn find(app: &App, id: &str, visitor: &str) -> Result<Option<Client>> {
    let nobody = Actor::public("oauth");
    let kept = app.db.read(&nobody, |tx| stored(tx, id))?;
    let Some(address) = document(id) else { return Ok(kept.map(|(client, _)| client)) };
    if let Some((client, fresh)) = &kept
        && fresh.is_some_and(|until| until > At::now())
    {
        return Ok(Some(client.clone()));
    }
    let limits = app.get::<Limits>();
    limits.published.check(visitor)?;
    let earlier = kept.map(|(client, _)| client);
    let Ok(address) = limits.outbound.check(address.as_str()) else { return Ok(None) };
    let Some(document) = limits.outbound.read(address, DOCUMENT).await else { return Ok(earlier) };
    let said = serde_json::from_slice::<Described>(&document.body).ok();
    let said = said.filter(|said| said.client_id.as_deref() == Some(id));
    let Some(client) = said.and_then(|said| Client::read(id.to_owned(), said, None)) else {
        return Ok(None);
    };
    let fresh = document.fresh.unwrap_or(USUAL).min(FRESH);
    let fresh = At::now() + TimeDelta::from_std(fresh).unwrap_or_default();
    app.db.write(&nobody, |tx| client.save(tx, Some(fresh)))?;
    Ok(Some(client))
}

/// An identifier that is the address of a document. The rules ask for a path, so the home page of
/// a site is not one.
fn document(id: &str) -> Option<Url> {
    let url = Url::parse(id).ok().filter(|_| id.len() <= ADDRESS)?;
    let safe = url.scheme() == "https" || here(&url);
    (safe && url.path() != "/").then_some(url)
}

/// Registers a program and answers with it and the secret it asked to keep.
pub(super) fn register(
    app: &App,
    said: Described,
    visitor: &str,
) -> std::result::Result<(Client, Option<String>), Refusal> {
    let limits = app.get::<Limits>();
    limits.registered.check(visitor)?;
    let method = said.token_endpoint_auth_method.as_deref().unwrap_or("none");
    let secret = match method {
        "none" => None,
        "client_secret_post" | "client_secret_basic" => Some(Pepper::token()),
        _ => return Err(Refusal::metadata("Use none, client_secret_post or client_secret_basic.")),
    };
    let id = format!("traza_client_{}", uuid::Uuid::new_v4().simple());
    let client = Client::read(id, said, secret.as_ref().map(sha256)).ok_or_else(|| {
        Refusal::redirect("Give 1 to 20 addresses that use https, localhost or an app scheme.")
    })?;
    app.db.write(&Actor::public("oauth"), |tx| client.save(tx, None))?;
    Ok((client, secret))
}

/// Forgets the programs that nobody has connected for a while.
pub(super) fn sweep(tx: &Tx) -> Result<()> {
    tx.run(
        "DELETE FROM oauth_client WHERE used_at < ?
           AND NOT EXISTS (SELECT 1 FROM connection c WHERE c.client_id = oauth_client.client_id)
           AND NOT EXISTS (SELECT 1 FROM oauth_request r WHERE r.client_id = oauth_client.client_id)",
        [tx.now() - TimeDelta::days(FORGOTTEN)],
    )?;
    Ok(())
}
