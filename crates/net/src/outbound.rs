//! Deliveries to addresses that customers choose, such as webhooks. They can only reach
//! public servers, never this network.

use std::{
    net::{IpAddr, SocketAddr},
    sync::Arc,
    time::Duration,
};

use reqwest::dns::{Addrs, Name, Resolve, Resolving};
use traza_kit::{Error, Result};
use url::Url;

/// Result of one delivery attempt.
#[derive(Debug, Clone)]
pub struct Delivery {
    pub status: Option<u16>,
    /// Stable reason when nothing was delivered.
    pub failure: Option<&'static str>,
    pub millis: u64,
    pub retry_after: Option<u64>,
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
                !name.contains('.') || name.ends_with(".local") || name.ends_with(".internal")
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
        let started = std::time::Instant::now();
        let mut request =
            self.client.post(url).header(http::header::CONTENT_TYPE, "application/json").body(body);
        for (name, value) in headers {
            request = request.header(*name, value);
        }
        let answer = request.send().await;
        let millis = started.elapsed().as_millis() as u64;
        match answer {
            Ok(answer) => Delivery {
                status: Some(answer.status().as_u16()),
                failure: (!answer.status().is_success()).then_some("RECEIVER_REFUSED"),
                millis,
                retry_after: answer
                    .headers()
                    .get("retry-after")
                    .and_then(|value| value.to_str().ok())
                    .and_then(|value| value.parse().ok()),
            },
            Err(error) => Delivery {
                status: None,
                failure: Some(if error.is_timeout() {
                    "RECEIVER_TIMEOUT"
                } else {
                    "RECEIVER_UNREACHABLE"
                }),
                millis,
                retry_after: None,
            },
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
