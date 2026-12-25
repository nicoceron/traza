//! The subscription of a hosted workspace, through Polar. Traza never sees a card. A notice
//! from Polar grants nothing by itself: it only makes Traza ask again.

use std::{
    collections::{HashMap, VecDeque},
    sync::Arc,
    time::{Duration, Instant},
};

use base64::{Engine, engine::general_purpose::STANDARD};
use hmac::{Hmac, KeyInit, Mac};
use http::{HeaderMap, HeaderName, Method, header};
use parking_lot::Mutex;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::Sha256;
use subtle::ConstantTimeEq;
use traza_db::{Actor, Tx};
use traza_kit::{At, Error, Result, choice};
use traza_net::{Answer, Content, Partner};
use traza_web::{App, Viewer};
use url::Url;

use crate::{local::TENANT, settings::Polar};

/// Version of Polar's API that this code was written for. Every answer must repeat it.
const API: &str = "2026-10";
/// Monthly price in cents of a dollar.
pub(crate) const PRICE: i64 = 9900;
/// How long a workspace that paid keeps working when Polar stops answering.
const GRACE: Duration = Duration::from_secs(3600);
/// Seconds between the clock of a notice and this one.
const TOLERANCE: i64 = 300;

choice! {
    pub enum Status {
        Inactive = "inactive" => "Sin suscripción",
        PaymentRequired = "payment_required" => "Pago pendiente",
        Active = "active" => "Activa",
    }
}

/// Where the subscription of a workspace stands.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Standing {
    pub status: Status,
    pub access: bool,
    pub period_end: Option<At>,
    /// Polar knows this workspace, so its receipts and its card can be managed there.
    pub portal: bool,
    /// It ends with the current period instead of renewing.
    pub canceling: bool,
}

/// The billing record of a workspace. Only workspaces that someone opened by paying have one.
#[derive(Debug, Clone)]
pub(crate) struct Account {
    pub owner: String,
    pub external: String,
    pub checkout: Option<String>,
    pub attempt: Option<At>,
    pub email: String,
}

#[derive(Clone)]
struct Known {
    standing: Standing,
    asked: Instant,
    until: Instant,
}

#[derive(Default)]
struct Memory {
    /// Goes up with each notice, so an answer that was on its way when it came is not kept.
    epoch: u64,
    known: HashMap<String, Known>,
    /// Workspaces being asked about in the background.
    asking: Vec<String>,
    notices: VecDeque<(Instant, String)>,
}

#[derive(Clone)]
pub struct Billing(Arc<Inner>);

struct Inner {
    cfg: Polar,
    partner: Partner,
    memory: Mutex<Memory>,
    /// Whether the seller account can charge today, and until when that answer is good.
    sales: tokio::sync::Mutex<Option<(Instant, bool)>>,
}

pub(crate) fn unavailable() -> Error {
    Error::unavailable(
        "BILLING_UNAVAILABLE",
        "No se pudo consultar la suscripción. Intenta de nuevo en unos minutos.",
    )
}

fn required() -> Error {
    Error::forbidden(
        "SUBSCRIPTION_REQUIRED",
        "Este espacio necesita una suscripción activa para guardar cambios.",
    )
}

pub(crate) fn account(tx: &Tx, tenant: &str) -> Result<Option<Account>> {
    tx.one(
        "SELECT b.owner_id, b.external_id, b.checkout_id, b.attempt_at, m.email
         FROM billing_workspace b
         JOIN identity_membership m ON m.principal_id = b.owner_id AND m.tenant_id = b.tenant_id
         WHERE b.tenant_id = ?",
        [tenant],
        |row| {
            Ok(Account {
                owner: row.get(0)?,
                external: row.get(1)?,
                checkout: row.get(2)?,
                attempt: row.get(3)?,
                email: row.get(4)?,
            })
        },
    )
}

/// Changes that never wait for a payment: paying, leaving, asking for help, and taking access
/// away from people and keys. A report shared by someone else and the files they ask for belong
/// to another workspace, which answers for its own subscription.
fn free(path: &str) -> bool {
    const START: [&str; 17] = [
        "/entrar",
        "/salir",
        "/empezar",
        "/suscripcion",
        "/team/personas/",
        "/team/espacios",
        "/shared",
        "/submit",
        "/sugerencias",
        "/support",
        "/v1/auth/",
        "/v1/billing/",
        "/v1/identity/members/",
        "/v1/shared/",
        "/v1/submissions/",
        "/v1/support/",
        "/api/polar/",
    ];
    const TAKE_AWAY: [(&str, &str); 4] = [
        ("/team/invitaciones/", "/retirar"),
        ("/integrations/", "/revocar"),
        ("/v1/identity/invites/", "/revoke"),
        ("/v1/service-accounts/", "/revoke"),
    ];
    START.iter().any(|start| path.starts_with(start))
        || TAKE_AWAY.iter().any(|(start, end)| path.starts_with(start) && path.ends_with(end))
}

impl Billing {
    pub fn new(cfg: Polar) -> Result<Self> {
        let partner = Partner::new(Duration::from_secs(5))?;
        Ok(Self(Arc::new(Inner {
            cfg,
            partner,
            memory: Mutex::default(),
            sales: tokio::sync::Mutex::new(None),
        })))
    }

    pub(crate) fn cfg(&self) -> &Polar {
        &self.0.cfg
    }

    /// The identifier that Polar uses for a workspace, if it pays.
    fn external(app: &App, tenant: Option<&str>) -> Result<Option<String>> {
        let Some(tenant) = tenant.filter(|tenant| *tenant != TENANT) else { return Ok(None) };
        let account = app.db.read(&Actor::public("billing"), |tx| account(tx, tenant))?;
        Ok(account.map(|account| account.external))
    }

    /// Whether the pages should warn that nothing can be saved. It answers with what is already
    /// known and asks Polar behind the request, so reading never waits for a payment service.
    pub(crate) fn suspended(app: &App, viewer: &Viewer) -> bool {
        let Ok(Some(external)) = Self::external(app, viewer.tenant.as_deref()) else {
            return false;
        };
        let Some(billing) = app.find::<Self>() else { return true };
        billing.known(external).is_some_and(|known| !known.standing.access)
    }

    /// Whether Traza goes on working by itself for a workspace. The first time it answers no,
    /// because it still has to ask Polar.
    pub(crate) fn works(app: &App, tenant: &str) -> bool {
        let external = match Self::external(app, Some(tenant)) {
            Ok(None) => return true,
            Ok(Some(external)) => external,
            Err(_) => return false,
        };
        let known = app.find::<Self>().and_then(|billing| billing.known(external));
        known.is_some_and(|known| {
            known.standing.access && known.standing.period_end.is_some_and(|end| end > At::now())
        })
    }

    /// What is already known of a workspace. It asks Polar again behind the request when that
    /// is old.
    fn known(&self, external: String) -> Option<Known> {
        let known = self.0.memory.lock().known.get(&external).cloned();
        if known.as_ref().is_none_or(|known| known.until <= Instant::now()) {
            self.ask_behind(external);
        }
        known
    }

    fn ask_behind(&self, external: String) {
        let mut memory = self.0.memory.lock();
        if memory.asking.contains(&external) {
            return;
        }
        memory.asking.push(external.clone());
        drop(memory);
        let billing = self.clone();
        tokio::spawn(async move {
            // A failure is already in the log, and the next request asks again.
            let _ = billing.standing(&external, false).await;
            billing.0.memory.lock().asking.retain(|one| *one != external);
        });
    }

    /// Refuses a change when the workspace should be paying and is not.
    pub(crate) fn admits(app: &App, viewer: &Viewer, path: &str) -> Result<()> {
        if free(path) {
            return Ok(());
        }
        let Some(external) = Self::external(app, viewer.tenant.as_deref())? else { return Ok(()) };
        let billing = app.find::<Self>().ok_or_else(required)?;
        let answer = tokio::task::block_in_place(|| {
            tokio::runtime::Handle::current().block_on(billing.standing(&external, false))
        });
        let access = match answer {
            Ok(standing) => standing.access,
            Err(error) => billing.recently_paid(&external).then_some(true).ok_or(error)?,
        };
        if access { Ok(()) } else { Err(required()) }
    }

    /// An outage of the payment service must not stop the work of someone who had just paid.
    fn recently_paid(&self, external: &str) -> bool {
        self.0.memory.lock().known.get(external).is_some_and(|known| {
            known.standing.access
                && known.asked.elapsed() < GRACE
                && known.standing.period_end.is_some_and(|end| end > At::now())
        })
    }

    /// Where a subscription stands. The answer is reused for up to a minute while it gives
    /// access, and for a few seconds while someone may be paying.
    pub(crate) async fn standing(&self, external: &str, now: bool) -> Result<Standing> {
        let known = self.0.memory.lock().known.get(external).cloned();
        if let Some(known) = known.filter(|known| !now && known.until > Instant::now()) {
            return Ok(known.standing);
        }
        let place = format!("customers/external/{external}/state");
        // A notice may come while Polar answers. The second answer already includes it.
        for _ in 0..2 {
            let epoch = self.0.memory.lock().epoch;
            let answer = self.ask(Method::GET, &place, &[], None).await?;
            let customer = match answer.status {
                404 => None,
                _ => Some(self.read::<Customer>("customers", &answer)?),
            };
            let (standing, seconds) = self.judge(external, customer)?;
            if self.keep(external, epoch, &standing, seconds) {
                return Ok(standing);
            }
        }
        Err(unavailable())
    }

    /// Remembers an answer, unless a notice made it old before it arrived.
    fn keep(&self, external: &str, epoch: u64, standing: &Standing, seconds: u64) -> bool {
        let mut memory = self.0.memory.lock();
        if memory.epoch != epoch {
            return false;
        }
        if memory.known.len() > 4096 {
            memory.known.clear();
        }
        let asked = Instant::now();
        let until = asked + Duration::from_secs(seconds);
        let known = Known { standing: standing.clone(), asked, until };
        memory.known.insert(external.to_owned(), known);
        true
    }

    /// Reads what Polar says of a customer, and for how many seconds to believe it.
    fn judge(&self, external: &str, customer: Option<Customer>) -> Result<(Standing, u64)> {
        let mut standing = Standing {
            status: Status::Inactive,
            access: false,
            period_end: None,
            portal: customer.is_some(),
            canceling: false,
        };
        let Some(customer) = customer else { return Ok((standing, 5)) };
        if customer.organization_id != self.0.cfg.organization
            || customer.external_id.as_deref() != Some(external)
            || customer.deleted_at.is_some()
        {
            return Err(unavailable());
        }
        let ours = |item: &&Subscription| item.product_id == self.0.cfg.product;
        for item in customer.active_subscriptions.iter().filter(ours) {
            if item.status != "active" {
                standing.status = Status::PaymentRequired;
                continue;
            }
            let end = item.current_period_end.ok_or_else(unavailable)?;
            let end = item.ends_at.map_or(end, |ends| ends.min(end));
            let left = (end - At::now()).num_seconds();
            let terms = item.recurring_interval.as_deref() == Some("month")
                && item.currency.as_deref() == Some("usd");
            if left > 0 && terms {
                standing.status = Status::Active;
                standing.access = true;
                standing.period_end = Some(end);
                standing.canceling = item.cancel_at_period_end;
                return Ok((standing, (left as u64).min(60)));
            }
        }
        Ok((standing, 5))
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
                let own = all.items.into_iter().find(|one| one.id == self.0.cfg.organization);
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
        let mut url = self.0.cfg.base.join(place).map_err(|_| unavailable())?;
        if !query.is_empty() {
            url.query_pairs_mut().extend_pairs(query);
        }
        let bearer = format!("Bearer {}", self.0.cfg.token.expose());
        let headers = [
            (header::AUTHORIZATION, bearer.as_str()),
            (HeaderName::from_static("polar-version"), API),
        ];
        let content = body.map_or(Content::Empty, Content::Json);
        self.0.partner.send(method, &url, &headers, content).await.map_err(|_| unavailable())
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
        let hosts = if self.0.cfg.sandbox {
            ["sandbox.polar.sh", "sandbox-checkout.polar.sh"]
        } else {
            ["polar.sh", "checkout.polar.sh"]
        };
        let known = url.scheme() == "https"
            && url.host_str().is_some_and(|host| hosts.contains(&host))
            && url.port().is_none();
        let stand_in =
            Partner::is_loopback(&self.0.cfg.base) && url.origin() == self.0.cfg.base.origin();
        let clean = url.username().is_empty() && url.password().is_none();
        if clean && (known || stand_in) { Ok(url) } else { Err(unavailable()) }
    }

    /// Checks a notice and forgets what was known, so the next question goes to Polar. A notice
    /// that already came does nothing.
    pub(crate) fn notice(&self, headers: &HeaderMap, body: &[u8]) -> Result<()> {
        let id = self.signed(headers, body)?;
        let version = headers.get("webhook-api-version").map(|value| value.as_bytes());
        let known = match version {
            Some(version) => version == API.as_bytes(),
            None => self.0.cfg.forwarded,
        };
        if !known || !serde_json::from_slice::<Value>(body).is_ok_and(|event| event.is_object()) {
            return Err(Error::forbidden("POLAR_VERSION_INVALID", "Ese aviso no se reconoce."));
        }
        let mut memory = self.0.memory.lock();
        let window = Duration::from_secs(2 * TOLERANCE as u64);
        while memory.notices.front().is_some_and(|(seen, _)| seen.elapsed() > window) {
            memory.notices.pop_front();
        }
        if memory.notices.iter().any(|(_, seen)| *seen == id) {
            return Ok(());
        }
        memory.notices.push_back((Instant::now(), id));
        memory.epoch += 1;
        let now = Instant::now();
        memory.known.values_mut().for_each(|known| known.until = now);
        Ok(())
    }

    /// Verifies the signature of a notice, as the Standard Webhooks convention writes it.
    fn signed(&self, headers: &HeaderMap, body: &[u8]) -> Result<String> {
        let invalid = || Error::forbidden("POLAR_SIGNATURE_INVALID", "La firma no es válida.");
        let text = |name: &str| headers.get(name).and_then(|value| value.to_str().ok());
        let (Some(id), Some(stamp), Some(signatures)) =
            (text("webhook-id"), text("webhook-timestamp"), text("webhook-signature"))
        else {
            return Err(invalid());
        };
        let sent: i64 = stamp.parse().map_err(|_| invalid())?;
        let away = At::now().timestamp().abs_diff(sent);
        if id.is_empty() || id.len() > 200 || away > TOLERANCE as u64 {
            return Err(invalid());
        }
        let mut mac =
            Hmac::<Sha256>::new_from_slice(self.0.cfg.webhook.expose()).map_err(|_| invalid())?;
        mac.update(format!("{id}.{stamp}.").as_bytes());
        mac.update(body);
        let expected = mac.finalize().into_bytes();
        let valid = signatures
            .split_whitespace()
            .filter_map(|one| STANDARD.decode(one.strip_prefix("v1,")?).ok())
            .any(|given| expected.as_slice().ct_eq(&given).into());
        if valid { Ok(id.to_owned()) } else { Err(invalid()) }
    }
}

/// What the public page of the plan says.
pub(crate) async fn plan(app: &App) -> Value {
    let billing = app.find::<Billing>();
    let payments = match billing {
        Some(billing) => billing.sells(false).await,
        None => false,
    };
    json!({"enabled": billing.is_some(), "payments": payments, "price": PRICE, "currency": "usd",
        "interval": "month", "sandbox": billing.is_some_and(|billing| billing.cfg().sandbox)})
}

#[derive(Deserialize)]
struct Customer {
    organization_id: String,
    external_id: Option<String>,
    deleted_at: Option<String>,
    active_subscriptions: Vec<Subscription>,
}

#[derive(Deserialize)]
struct Subscription {
    product_id: String,
    status: String,
    current_period_end: Option<At>,
    ends_at: Option<At>,
    recurring_interval: Option<String>,
    currency: Option<String>,
    #[serde(default)]
    cancel_at_period_end: bool,
}

#[derive(Deserialize)]
pub(crate) struct Listed<T> {
    pub items: Vec<T>,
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
