//! Deliveries to addresses that customers choose, such as webhooks. They can only reach
//! public servers, never this network.

use std::{
    net::{IpAddr, SocketAddr},
    sync::Arc,
    time::Duration,
};

use reqwest::dns::{Addrs, Name, Resolve, Resolving};
use sha2::{Digest, Sha256};
use traza_kit::{Error, Result};
use url::Url;

/// Largest answer that is read. A receiver only has to say that it got the message.
const ANSWER: usize = 4096;

/// Endings of names that only mean something inside a network.
const INSIDE: [&str; 5] = [".localhost", ".local", ".internal", ".test", ".invalid"];

/// How far one message got.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Failure {
    /// The server said no.
    Refused,
    /// The server says it accepted the message in an answer too long to be read.
    TooLong,
    /// Nobody knows whether it arrived.
    Unknown,
}

/// Result of sending one message.
#[derive(Debug, Clone)]
pub struct Delivery {
    pub status: Option<u16>,
    pub failure: Option<Failure>,
    /// Digest of the answer, which is not kept.
    pub answer_sha256: Option<String>,
}

pub struct Outbound {
    client: reqwest::Client,
    /// Lets local test receivers be reached. Never set in a hosted installation.
    loopback: bool,
}

struct PublicOnly {
    loopback: bool,
}

impl Resolve for PublicOnly {
    fn resolve(&self, name: Name) -> Resolving {
        let loopback = self.loopback;
        Box::pin(async move {
            let found: Vec<SocketAddr> = tokio::net::lookup_host((name.as_str(), 0))
                .await?
                .filter(|address| public(address.ip()) || (loopback && address.ip().is_loopback()))
                .collect();
            if found.is_empty() {
                return Err("address is not public".into());
            }
            Ok(Box::new(found.into_iter()) as Addrs)
        })
    }
}

impl Outbound {
    pub fn new(loopback: bool) -> Result<Self> {
        let client = reqwest::Client::builder()
            .user_agent(concat!("Traza-Webhook/", env!("CARGO_PKG_VERSION")))
            .redirect(reqwest::redirect::Policy::none())
            .connect_timeout(Duration::from_secs(5))
            .timeout(Duration::from_secs(15))
            .dns_resolver(Arc::new(PublicOnly { loopback }))
            .no_proxy()
            .build()
            .map_err(Error::internal)?;
        Ok(Self { client, loopback })
    }

    /// Checks an address before saving it.
    pub fn check(&self, address: &str) -> Result<Url> {
        let refuse = |message: &'static str| Err(Error::invalid("WEBHOOK_URL_INVALID", message));
        let Ok(url) = Url::parse(address) else {
            return refuse("Escribe una dirección completa.");
        };
        let local = self.loopback && matches!(url.host_str(), Some("localhost" | "127.0.0.1"));
        if url.scheme() != "https" && !local {
            return refuse("La dirección debe empezar por https.");
        }
        if !url.username().is_empty() || url.password().is_some() || url.fragment().is_some() {
            return refuse("La dirección no puede llevar credenciales.");
        }
        let private = match url.host() {
            Some(url::Host::Ipv4(ip)) => !public(ip.into()),
            Some(url::Host::Ipv6(ip)) => !public(ip.into()),
            Some(url::Host::Domain(name)) => {
                !name.contains('.') || INSIDE.iter().any(|ending| name.ends_with(ending))
            }
            None => true,
        };
        if private && !local {
            return refuse("La dirección debe ser pública.");
        }
        Ok(url)
    }

    pub async fn post(
        &self,
        url: Url,
        headers: &[(&'static str, String)],
        body: String,
    ) -> Delivery {
        let mut request =
            self.client.post(url).header(http::header::CONTENT_TYPE, "application/json").body(body);
        for (name, value) in headers {
            request = request.header(*name, value);
        }
        let unknown =
            |status| Delivery { status, failure: Some(Failure::Unknown), answer_sha256: None };
        let Ok(mut answer) = request.send().await else { return unknown(None) };
        let status = answer.status();
        let mut digest = Sha256::new();
        let mut read = 0;
        loop {
            match answer.chunk().await {
                Ok(Some(chunk)) => {
                    read += chunk.len();
                    if read > ANSWER {
                        break;
                    }
                    digest.update(&chunk);
                }
                Ok(None) => break,
                Err(_) => return unknown(Some(status.as_u16())),
            }
        }
        let failure = if !status.is_success() {
            Some(Failure::Refused)
        } else {
            (read > ANSWER).then_some(Failure::TooLong)
        };
        Delivery {
            status: Some(status.as_u16()),
            failure,
            answer_sha256: (read <= ANSWER).then(|| hex::encode(digest.finalize())),
        }
    }
}

/// Whether an address belongs to the open internet.
fn public(ip: IpAddr) -> bool {
    match ip.to_canonical() {
        IpAddr::V4(ip) => {
            let [a, b, ..] = ip.octets();
            !(ip.is_private()
                || ip.is_loopback()
                || ip.is_link_local()
                || ip.is_broadcast()
                || ip.is_documentation()
                || ip.is_multicast()
                || ip.is_unspecified()
                || a == 0
                || a >= 240
                || (a == 100 && (64..128).contains(&b))
                || (a == 192 && b == 0)
                || (a == 198 && (18..20).contains(&b)))
        }
        IpAddr::V6(ip) => {
            let first = ip.segments()[0];
            // Global unicast only, without documentation and transition ranges.
            (0x2000..0x4000).contains(&first)
                && !(first == 0x2001 && ip.segments()[1] < 0x0200)
                && !(first == 0x2001 && ip.segments()[1] == 0x0db8)
                && first != 0x2002
        }
    }
}
