//! Bounded reads from public sources.

use std::{
    collections::HashMap,
    path::PathBuf,
    sync::{
        Arc,
        atomic::{AtomicU8, Ordering},
    },
    time::{Duration, Instant},
};

use bytes::{Bytes, BytesMut};
use parking_lot::Mutex;
use serde::{Deserialize, Serialize};
use tokio::sync::Semaphore;
use traza_kit::{At, Error, Result, sha256};
use url::Url;

/// What the installation may ask public sources.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Access {
    /// Nothing leaves this computer. Only stored data is used.
    Off,
    /// Small queries, only when a person asks for something.
    OnDemand,
    /// Also complete downloads.
    Bulk,
}

impl Access {
    pub const fn label(self) -> &'static str {
        match self {
            Self::Off => "Consultas en vivo apagadas",
            Self::OnDemand => "Consultas en vivo",
            Self::Bulk => "Consultas y descargas",
        }
    }
}

pub struct NetConfig {
    pub cache: PathBuf,
    pub access: Access,
    /// Hosts that may be read, such as `www.datos.gov.co`. A leading dot allows subdomains.
    pub hosts: Vec<String>,
    /// Sends every request for a host somewhere else, and `*` those for any other host. Used to
    /// replay recorded sources.
    pub reroute: Vec<(String, Url)>,
}

/// Where an answer came from.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Via {
    Live,
    /// Read before and still fresh.
    Cache,
    /// The source failed, so this is the last good answer.
    Stale,
    /// A complete table stored in this installation.
    Local,
}

/// One bounded read.
#[derive(Debug, Clone)]
pub struct Fetch {
    pub url: Url,
    pub headers: Vec<(&'static str, String)>,
    pub max_bytes: usize,
    pub timeout: Duration,
    /// How long a stored answer counts as current.
    pub fresh: Duration,
    /// Whether an older answer is better than none when the source fails.
    pub stale: bool,
    pub bulk: bool,
}

impl Fetch {
    pub fn new(url: Url) -> Self {
        Self {
            url,
            headers: Vec::new(),
            max_bytes: 16_000_000,
            timeout: Duration::from_secs(30),
            fresh: Duration::from_secs(900),
            stale: true,
            bulk: false,
        }
    }
    #[must_use]
    pub fn header(mut self, name: &'static str, value: impl Into<String>) -> Self {
        self.headers.push((name, value.into()));
        self
    }
    #[must_use]
    pub fn max_bytes(mut self, max: usize) -> Self {
        self.max_bytes = max;
        self
    }
    #[must_use]
    pub fn timeout(mut self, seconds: u64) -> Self {
        self.timeout = Duration::from_secs(seconds);
        self
    }
    #[must_use]
    pub fn fresh(mut self, seconds: u64) -> Self {
        self.fresh = Duration::from_secs(seconds);
        self
    }
    /// Never answer with something older than `fresh`.
    #[must_use]
    pub fn strict(mut self) -> Self {
        self.stale = false;
        self
    }
    /// Part of a complete download, which needs its own permission.
    #[must_use]
    pub fn bulk(mut self) -> Self {
        self.bulk = true;
        self
    }
}

#[derive(Debug, Clone)]
pub struct Reply {
    pub url: Url,
    pub bytes: Bytes,
    pub media_type: String,
    pub sha256: String,
    pub fetched_at: At,
    pub via: Via,
}

impl Reply {
    pub fn json<T: serde::de::DeserializeOwned>(&self) -> Result<T> {
        serde_json::from_slice(&self.bytes).map_err(|error| {
            tracing::warn!(url = %self.url, %error, "source answered something unexpected");
            Error::unavailable(
                "SOURCE_FORMAT_CHANGED",
                "La fuente respondió en un formato inesperado.",
            )
        })
    }
}

#[derive(Serialize, Deserialize)]
struct Stored {
    url: String,
    media_type: String,
    sha256: String,
    fetched_at: At,
}

struct Host {
    slots: Semaphore,
    /// Set after repeated failures so people get an answer at once instead of a long wait.
    rest_until: Mutex<Option<Instant>>,
    failures: AtomicU8,
}

/// Reads public sources within limits and remembers what they said.
pub struct Net {
    client: reqwest::Client,
    config: NetConfig,
    access: AtomicU8,
    /// Complete copies wait in a line of their own, so nobody waits behind them.
    hosts: Mutex<HashMap<(String, bool), Arc<Host>>>,
}

impl Net {
    pub fn new(config: NetConfig) -> Result<Self> {
        let hosts = config.hosts.clone();
        let policy = reqwest::redirect::Policy::custom(move |attempt| {
            let known = attempt.url().host_str().is_some_and(|host| allowed(&hosts, host));
            if known && attempt.previous().len() < 5 { attempt.follow() } else { attempt.stop() }
        });
        let client = reqwest::Client::builder()
            .user_agent(concat!("Traza/", env!("CARGO_PKG_VERSION")))
            .redirect(policy)
            .connect_timeout(Duration::from_secs(10))
            .pool_idle_timeout(Duration::from_secs(60))
            .build()
            .map_err(Error::internal)?;
        let access = AtomicU8::new(config.access as u8);
        Ok(Self { client, config, access, hosts: Mutex::default() })
    }

    pub fn access(&self) -> Access {
        match self.access.load(Ordering::Relaxed) {
            0 => Access::Off,
            1 => Access::OnDemand,
            _ => Access::Bulk,
        }
    }

    pub fn set_access(&self, access: Access) {
        self.access.store(access as u8, Ordering::Relaxed);
    }

    /// Whether this installation may ever read a host. Sources can still be off.
    pub fn allows(&self, host: &str) -> bool {
        allowed(&self.config.hosts, host)
    }

    /// Where a request for an address goes: there, or to what stands for its host.
    pub fn route(&self, url: &Url) -> Url {
        let stands = |host: &str| self.config.reroute.iter().find(|(from, _)| from == host);
        let named = stands(url.host_str().unwrap_or_default());
        let Some((_, base)) = named.or_else(|| stands("*")) else { return url.clone() };
        let mut target = base.clone();
        target.set_path(url.path());
        target.set_query(url.query());
        target
    }

    /// Error shown when live queries are off.
    pub fn off() -> Error {
        Error::unavailable(
            "LIVE_DATA_OFF",
            "Las consultas en vivo están apagadas. Traza no ha leído esta fuente.",
        )
    }

    /// Error for complete copies, which only the owner of the computer can open.
    pub fn locked() -> Error {
        Error::forbidden("BULK_LOCKED", "Las copias completas están cerradas en esta instalación.")
    }

    /// Reads one address: from storage when fresh, otherwise from the source.
    pub async fn get(&self, fetch: Fetch) -> Result<Reply> {
        let name = fetch.url.host_str().unwrap_or_default().to_owned();
        if !allowed(&self.config.hosts, &name) {
            return Err(Error::forbidden("SOURCE_NOT_ALLOWED", "Traza no lee esa dirección."));
        }
        let key = sha256(format!(
            "{}|{:?}",
            fetch.url,
            fetch.headers.iter().map(|h| h.0).collect::<Vec<_>>()
        ));
        let stored = if fetch.bulk { None } else { self.stored(&key, &fetch.url) };
        if let Some(reply) = &stored
            && (At::now() - reply.fetched_at).to_std().unwrap_or_default() < fetch.fresh
        {
            return Ok(reply.clone());
        }
        let last = |error: Error| match stored.clone().filter(|_| fetch.stale) {
            Some(reply) => Ok(Reply { via: Via::Stale, ..reply }),
            None => Err(error),
        };
        match (self.access(), fetch.bulk) {
            (Access::Off, _) => return last(Self::off()),
            (Access::OnDemand, true) => return Err(Self::locked()),
            _ => {}
        }
        let host = self.host(&name, fetch.bulk);
        if host.rest_until.lock().is_some_and(|until| Instant::now() < until) {
            return last(resting());
        }
        match self.read(&fetch, &name, &host).await {
            Ok(reply) => {
                host.failures.store(0, Ordering::Relaxed);
                if !fetch.bulk {
                    self.store(&key, &reply);
                }
                Ok(reply)
            }
            Err(error) => {
                if error.retryable() && host.failures.fetch_add(1, Ordering::Relaxed) >= 4 {
                    host.failures.store(0, Ordering::Relaxed);
                    *host.rest_until.lock() = Some(Instant::now() + Duration::from_secs(60));
                }
                last(error)
            }
        }
    }

    async fn read(&self, fetch: &Fetch, name: &str, host: &Host) -> Result<Reply> {
        let _slot = tokio::time::timeout(fetch.timeout, host.slots.acquire())
            .await
            .ok()
            .and_then(std::result::Result::ok)
            .ok_or_else(|| {
                Error::unavailable("SOURCE_BUSY", "La fuente está ocupada. Intenta en un momento.")
            })?;
        let target = self.route(&fetch.url);
        let mut wait = Duration::from_millis(400);
        for attempt in 0..3 {
            let mut request = self.client.get(target.clone()).timeout(fetch.timeout);
            for (header, value) in &fetch.headers {
                request = request.header(*header, value);
            }
            match request.send().await {
                Ok(answer) if answer.status().is_success() => {
                    return collect(answer, fetch).await;
                }
                Ok(answer) => {
                    let status = answer.status();
                    let again = status.as_u16() == 429 || status.is_server_error();
                    if !again || attempt == 2 {
                        tracing::warn!(host = name, status = status.as_u16(), "source refused");
                        return Err(refusal(status.as_u16()));
                    }
                    let asked = answer
                        .headers()
                        .get("retry-after")
                        .and_then(|value| value.to_str().ok())
                        .and_then(|value| value.parse::<u64>().ok());
                    if let Some(seconds) = asked {
                        wait = wait.max(Duration::from_secs(seconds.min(8)));
                    }
                }
                Err(error) => {
                    tracing::warn!(host = name, timeout = error.is_timeout(), "source unreachable");
                    if attempt == 2 || error.is_timeout() {
                        return Err(Error::unavailable(
                            "SOURCE_UNAVAILABLE",
                            "La fuente oficial no respondió a tiempo.",
                        )
                        .with("host", name));
                    }
                }
            }
            tokio::time::sleep(wait + Duration::from_millis(rand::random_range(0..200))).await;
            wait *= 3;
        }
        Err(resting())
    }

    fn host(&self, name: &str, bulk: bool) -> Arc<Host> {
        self.hosts
            .lock()
            .entry((name.to_owned(), bulk))
            .or_insert_with(|| {
                Arc::new(Host {
                    slots: Semaphore::new(if bulk { 1 } else { 6 }),
                    rest_until: Mutex::new(None),
                    failures: AtomicU8::new(0),
                })
            })
            .clone()
    }

    fn file(&self, key: &str) -> PathBuf {
        self.config.cache.join(&key[..2]).join(format!("{key}.zst"))
    }

    fn stored(&self, key: &str, url: &Url) -> Option<Reply> {
        let packed = std::fs::read(self.file(key)).ok()?;
        let plain = zstd::decode_all(packed.as_slice()).ok()?;
        let split = plain.iter().position(|byte| *byte == b'\n')?;
        let head: Stored = serde_json::from_slice(&plain[..split]).ok()?;
        let bytes = Bytes::copy_from_slice(&plain[split + 1..]);
        (head.url == url.as_str() && sha256(&bytes) == head.sha256).then(|| Reply {
            url: url.clone(),
            bytes,
            media_type: head.media_type,
            sha256: head.sha256,
            fetched_at: head.fetched_at,
            via: Via::Cache,
        })
    }

    fn store(&self, key: &str, reply: &Reply) {
        let head = Stored {
            url: reply.url.to_string(),
            media_type: reply.media_type.clone(),
            sha256: reply.sha256.clone(),
            fetched_at: reply.fetched_at,
        };
        let mut plain = serde_json::to_vec(&head).unwrap_or_default();
        plain.push(b'\n');
        plain.extend_from_slice(&reply.bytes);
        let path = self.file(key);
        let written =
            zstd::encode_all(plain.as_slice(), 3).map_err(Error::from).and_then(|packed| {
                let partial =
                    path.with_extension(format!("{}.part", uuid::Uuid::new_v4().simple()));
                traza_db::write_private(&partial, &packed)?;
                Ok(std::fs::rename(partial, &path)?)
            });
        if let Err(error) = written {
            tracing::warn!(%error, "answer not cached");
        }
    }
}

async fn collect(mut answer: reqwest::Response, fetch: &Fetch) -> Result<Reply> {
    let too_large =
        || Error::unavailable("SOURCE_TOO_LARGE", "La respuesta de la fuente supera el límite.");
    if answer.content_length().is_some_and(|length| length > fetch.max_bytes as u64) {
        return Err(too_large());
    }
    let media_type = answer
        .headers()
        .get(http::header::CONTENT_TYPE)
        .and_then(|value| value.to_str().ok())
        .unwrap_or("application/octet-stream")
        .to_owned();
    let mut bytes = BytesMut::new();
    while let Some(chunk) = answer.chunk().await.map_err(|_| {
        Error::unavailable("SOURCE_INTERRUPTED", "La fuente cortó la respuesta a la mitad.")
    })? {
        if bytes.len() + chunk.len() > fetch.max_bytes {
            return Err(too_large());
        }
        bytes.extend_from_slice(&chunk);
    }
    let bytes = bytes.freeze();
    Ok(Reply {
        url: fetch.url.clone(),
        sha256: sha256(&bytes),
        bytes,
        media_type,
        fetched_at: At::now(),
        via: Via::Live,
    })
}

fn allowed(hosts: &[String], name: &str) -> bool {
    hosts
        .iter()
        .any(|host| host == name || (host.starts_with('.') && name.ends_with(host.as_str())))
}

fn resting() -> Error {
    Error::unavailable(
        "SOURCE_RESTING",
        "La fuente oficial viene fallando. Traza volverá a intentar en un minuto.",
    )
}

fn refusal(status: u16) -> Error {
    match status {
        404 | 410 => Error::missing("SOURCE_GONE", "La fuente ya no publica este recurso."),
        401 | 403 => Error::unavailable("SOURCE_DENIED", "La fuente no permitió la consulta."),
        429 => Error::unavailable(
            "SOURCE_RATE_LIMITED",
            "La fuente pidió esperar antes de consultar más.",
        ),
        400 | 422 => {
            Error::unavailable("SOURCE_REJECTED_QUERY", "La fuente no aceptó la consulta.")
        }
        _ => Error::unavailable("SOURCE_UNAVAILABLE", "La fuente oficial tuvo una falla."),
    }
    .with("status", status)
}
