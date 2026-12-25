//! The conversation with Polar: what it says about a customer, and whether it can charge today.

use std::time::{Duration, Instant};

use http::{HeaderName, Method, header};
use serde::Deserialize;
use serde_json::Value;
use traza_kit::{At, Result};
use traza_net::{Answer, Content, Partner};
use url::Url;

use super::{Billing, Card, Said, unavailable};
use crate::plan::term::{Next, State};

/// Version of Polar's API that this code was written for. Every answer must repeat it.
pub(super) const API: &str = "2026-10";
/// Subscriptions that can no longer charge.
const OVER: [&str; 3] = ["canceled", "incomplete_expired", "trial_ended"];

impl Billing {
    /// Reads what Polar says of every subscription of a workspace, and for how many seconds to
    /// believe it: a minute while it works, and very little while someone may be paying.
    pub(super) async fn subscriptions(&self, external: &str) -> Result<(Said, u64)> {
        let query = [("external_customer_id", external), ("limit", "100")];
        let answer = self.ask(Method::GET, "subscriptions/", &query, None).await?;
        let all: Listed<Subscription> = self.read("subscriptions", &answer)?;
        self.judge(external, all.items)
    }

    fn judge(&self, external: &str, items: Vec<Subscription>) -> Result<(Said, u64)> {
        let mut said = Said { portal: !items.is_empty(), ..Said::default() };
        for item in items {
            let customer = &item.customer;
            if customer.external_id.as_deref() != Some(external)
                || customer.organization_id != self.cfg().organization
                || customer.deleted_at.is_some()
            {
                return Err(unavailable());
            }
            if !OVER.contains(&item.status.as_str()) {
                said.pending = true;
                let better = |card: &Card| said.card.as_ref().is_none_or(|kept| card.beats(kept));
                if let Some(card) = self.card(&item)?.filter(better) {
                    said.card = Some(card);
                }
            }
        }
        let works = said.card.as_ref().filter(|card| card.state == State::Active);
        let seconds = works.map_or(5, |card| (card.ends - At::now()).num_seconds().clamp(5, 60));
        Ok((said, seconds as u64))
    }

    /// A subscription to one of our plans, on the terms that we sell it.
    fn card(&self, item: &Subscription) -> Result<Option<Card>> {
        let Some((tier, every)) = self.cfg().sold(&item.product_id) else { return Ok(None) };
        let state = match item.status.as_str() {
            "active" | "trialing" => State::Active,
            "past_due" | "unpaid" => State::Late,
            _ => return Ok(None),
        };
        let terms = item.recurring_interval.as_deref() == Some(every.as_str())
            && item.currency.as_deref() == Some("usd");
        if !terms {
            tracing::warn!(product = item.product_id, "a subscription has other terms");
            return Ok(None);
        }
        let ends = item.current_period_end.ok_or_else(unavailable)?;
        let next = item.pending_update.as_ref().and_then(|update| {
            let (tier, every) = self.cfg().sold(update.product_id.as_deref()?)?;
            Some(Next { plan: tier.id().into(), every, at: update.applies_at })
        });
        Ok(Some(Card {
            id: item.id.clone(),
            tier,
            every,
            state,
            starts: item.current_period_start.unwrap_or(ends),
            ends: item.ends_at.map_or(ends, |last| last.min(ends)),
            late: item.past_due_at,
            canceling: item.cancel_at_period_end,
            next,
        }))
    }

    /// Whether the seller account can charge and renew. Pages offer to pay only when it can.
    pub(crate) async fn sells(&self, now: bool) -> bool {
        let mut kept = self.0.sales.lock().await;
        if let Some((_, sells)) = kept.filter(|(until, _)| !now && *until > Instant::now()) {
            return sells;
        }
        let answer = self.ask(Method::GET, "organizations/", &[], None).await;
        let found = answer.and_then(|answer| self.read::<Listed<Seller>>("organizations", &answer));
        let (sells, seconds) = match found {
            Ok(all) => {
                let own = all.items.into_iter().find(|one| one.id == self.cfg().organization);
                let can = own.and_then(|one| one.capabilities).unwrap_or_default();
                (can.checkout_payments && can.subscription_renewals, 60)
            }
            Err(_) => (false, 10),
        };
        *kept = Some((Instant::now() + Duration::from_secs(seconds), sells));
        sells
    }

    pub(crate) async fn ask(
        &self,
        method: Method,
        place: &str,
        query: &[(&str, &str)],
        body: Option<&Value>,
    ) -> Result<Answer> {
        let mut url = self.cfg().base.join(place).map_err(|_| unavailable())?;
        if !query.is_empty() {
            url.query_pairs_mut().extend_pairs(query);
        }
        let bearer = format!("Bearer {}", self.cfg().token.expose());
        let headers = [
            (header::AUTHORIZATION, bearer.as_str()),
            (HeaderName::from_static("polar-version"), API),
        ];
        let content = body.map_or(Content::Empty, Content::Json);
        let partner = if method == Method::PATCH { &self.0.patient } else { &self.0.partner };
        partner.send(method, &url, &headers, content).await.map_err(|_| unavailable())
    }

    /// Reads a good answer. A bad one leaves in the log which operation failed and nothing that
    /// Polar said, because it can quote the customer.
    pub(crate) fn read<T: serde::de::DeserializeOwned>(
        &self,
        operation: &'static str,
        answer: &Answer,
    ) -> Result<T> {
        let good = (200..300).contains(&answer.status);
        if !good || answer.header("polar-version") != Some(API) {
            tracing::warn!(operation, status = answer.status, "payment service refused");
            return Err(unavailable());
        }
        answer.json().map_err(|_| unavailable())
    }

    /// An address of Polar where someone may be sent to pay.
    pub(crate) fn trusted(&self, address: Option<&str>) -> Result<Url> {
        let url = address.and_then(|text| Url::parse(text).ok()).ok_or_else(unavailable)?;
        let hosts = if self.cfg().sandbox {
            ["sandbox.polar.sh", "sandbox-checkout.polar.sh"]
        } else {
            ["polar.sh", "checkout.polar.sh"]
        };
        let known = url.scheme() == "https"
            && url.host_str().is_some_and(|host| hosts.contains(&host))
            && url.port().is_none();
        let stand_in =
            Partner::is_loopback(&self.cfg().base) && url.origin() == self.cfg().base.origin();
        let clean = url.username().is_empty() && url.password().is_none();
        if clean && (known || stand_in) { Ok(url) } else { Err(unavailable()) }
    }
}

#[derive(Deserialize)]
pub(crate) struct Listed<T> {
    pub items: Vec<T>,
}

#[derive(Deserialize)]
struct Subscription {
    id: String,
    product_id: String,
    status: String,
    customer: Customer,
    current_period_start: Option<At>,
    current_period_end: Option<At>,
    ends_at: Option<At>,
    past_due_at: Option<At>,
    recurring_interval: Option<String>,
    currency: Option<String>,
    #[serde(default)]
    cancel_at_period_end: bool,
    pending_update: Option<Update>,
}

#[derive(Deserialize)]
struct Customer {
    organization_id: String,
    external_id: Option<String>,
    deleted_at: Option<String>,
}

#[derive(Deserialize)]
struct Update {
    applies_at: At,
    product_id: Option<String>,
}

#[derive(Deserialize)]
struct Seller {
    id: String,
    capabilities: Option<Capabilities>,
}

#[derive(Default, Deserialize)]
struct Capabilities {
    #[serde(default)]
    checkout_payments: bool,
    #[serde(default)]
    subscription_renewals: bool,
}
