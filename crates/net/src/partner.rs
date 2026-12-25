//! Private exchanges with a service this installation is configured to use, such as the sign-in
//! provider and the payment provider. They carry credentials and personal data, so a log line
//! names the host and the outcome and nothing else.

use std::time::{Duration, Instant};

use bytes::{Bytes, BytesMut};
use futures::StreamExt;
use http::{HeaderMap, HeaderName, HeaderValue, Method, header};
use serde::de::DeserializeOwned;
use serde_json::Value;
use traza_kit::{Error, Result};
use url::Url;

/// Key sets and payment records are a few kilobytes.
const ANSWER_LIMIT: usize = 1_000_000;

pub struct Partner {
    client: reqwest::Client,
}

pub enum Content<'a> {
    Empty,
    Form(&'a [(&'a str, &'a str)]),
    Json(&'a Value),
}

pub struct Answer {
    pub status: u16,
    pub headers: HeaderMap,
    body: Bytes,
}

impl Answer {
    pub fn json<T: DeserializeOwned>(&self) -> Result<T> {
        serde_json::from_slice(&self.body).map_err(|_| unavailable())
    }

    pub fn header(&self, name: &str) -> Option<&str> {
        self.headers.get(name)?.to_str().ok()
    }
}

impl Partner {
    pub fn new(timeout: Duration) -> Result<Self> {
        let client = reqwest::Client::builder()
            .user_agent(concat!("Traza/", env!("CARGO_PKG_VERSION")))
            .redirect(reqwest::redirect::Policy::none())
            .connect_timeout(timeout.min(Duration::from_secs(5)))
            .timeout(timeout)
            .no_proxy()
            .build()
            .map_err(Error::internal)?;
        Ok(Self { client })
    }

    /// Whether credentials may travel to this address: encrypted, or without leaving this
    /// computer.
    pub fn accepts(url: &Url) -> bool {
        let clean =
            url.username().is_empty() && url.password().is_none() && url.fragment().is_none();
        clean && url.host().is_some() && (url.scheme() == "https" || Self::is_loopback(url))
    }

    /// Whether an address is a plain one inside this computer, as a stand-in for a provider is.
    pub fn is_loopback(url: &Url) -> bool {
        url.scheme() == "http"
            && match url.host() {
                Some(url::Host::Ipv4(ip)) => ip.is_loopback(),
                Some(url::Host::Ipv6(ip)) => ip.is_loopback(),
                Some(url::Host::Domain(name)) => name == "localhost",
                None => false,
            }
    }

    /// Sends one request and reads the whole answer, whatever its status. It never follows a
    /// redirect, because the credentials belong to the configured address only.
    pub async fn send(
        &self,
        method: Method,
        url: &Url,
        headers: &[(HeaderName, &str)],
        content: Content<'_>,
    ) -> Result<Answer> {
        if !Self::accepts(url) {
            return Err(unavailable());
        }
        let mut request = self
            .client
            .request(method, url.clone())
            .header(header::ACCEPT, HeaderValue::from_static("application/json"));
        for (name, value) in headers {
            let mut value = HeaderValue::from_str(value).map_err(|_| unavailable())?;
            value.set_sensitive(true);
            request = request.header(name, value);
        }
        request = match content {
            Content::Empty => request,
            Content::Form(fields) => request.form(fields),
            Content::Json(value) => request.json(value),
        };
        let host = url.host_str().unwrap_or_default();
        let started = Instant::now();
        let outcome = read(request).await;
        let millis = started.elapsed().as_millis() as u64;
        match outcome {
            Ok(answer) => {
                tracing::info!(host, status = answer.status, millis, "partner answered");
                Ok(answer)
            }
            Err(reason) => {
                tracing::warn!(host, reason, millis, "partner did not answer");
                Err(unavailable())
            }
        }
    }
}

async fn read(request: reqwest::RequestBuilder) -> std::result::Result<Answer, &'static str> {
    // The text of a network error includes the address, so only its kind is kept.
    let reason = |error: reqwest::Error| {
        if error.is_timeout() {
            "timeout"
        } else if error.is_connect() {
            "unreachable"
        } else {
            "interrupted"
        }
    };
    let reply = request.send().await.map_err(reason)?;
    let (status, headers) = (reply.status().as_u16(), reply.headers().clone());
    let mut body = BytesMut::new();
    let mut stream = reply.bytes_stream();
    while let Some(part) = stream.next().await {
        let part = part.map_err(reason)?;
        if body.len() + part.len() > ANSWER_LIMIT {
            return Err("answer too large");
        }
        body.extend_from_slice(&part);
    }
    Ok(Answer { status, headers, body: body.freeze() })
}

fn unavailable() -> Error {
    Error::unavailable(
        "PARTNER_UNAVAILABLE",
        "Un servicio externo no respondió. Intenta de nuevo en unos minutos.",
    )
}
