//! Paying for a plan, changing it and managing the subscription. Paying happens on Polar's own
//! pages; Traza opens the right one and never charges twice for the same workspace.

use http::Method;
use serde::Deserialize;
use serde_json::{Value, json};
use traza_kit::{Check, Error, Result, Rule, fmt, rule};
use traza_web::{Caller, Via};
use url::Url;

use crate::{
    billing::{Account, Billing, Card, Listed, account, unavailable},
    plan::{
        Every, Measure, Plan, people, plans,
        term::{State, Tier},
    },
};

#[derive(Deserialize)]
struct Checkout {
    id: String,
    status: String,
    url: Option<String>,
    external_customer_id: Option<String>,
    organization_id: Option<String>,
    product_id: Option<String>,
    amount: Option<i64>,
    currency: Option<String>,
}

#[derive(Deserialize)]
struct Portal {
    customer_portal_url: Option<String>,
}

/// A plan as a form or an address names it. Without a name it is the one that people try.
#[derive(Debug, Clone, Default, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Wanted {
    pub plan: Option<String>,
    #[serde(default)]
    pub interval: Every,
}

impl Check for Wanted {
    fn check(&self) -> std::result::Result<(), Rule> {
        let known = |id: &String| plans().find(id).is_some();
        rule!(self.plan.as_ref().is_none_or(known), "PLAN_UNKNOWN", "plan");
        Ok(())
    }
}

impl Wanted {
    pub fn choice(&self) -> Choice {
        let named = self.plan.as_deref().and_then(|id| plans().find(id));
        Choice { plan: named.unwrap_or(plans().trial().0), every: self.interval }
    }
}

#[derive(Debug, Clone, Copy)]
pub(crate) struct Choice {
    pub plan: &'static Plan,
    pub every: Every,
}

pub(crate) fn configured(caller: &Caller) -> Result<&Billing> {
    caller.app.find::<Billing>().ok_or_else(unavailable)
}

/// The billing record of the caller's workspace. Payments are a matter of people, so a key
/// cannot see or change anything about them.
pub(crate) fn own_account(caller: &Caller) -> Result<Option<Account>> {
    if caller.viewer.via != Via::Session {
        return Err(Error::unauthorized("SESSION_INVALID", "Entra con tu cuenta para continuar."));
    }
    caller.read(|tx| account(tx, tx.tenant()?))
}

/// Whether the caller is who pays. That person also administers the workspace.
pub(crate) fn manages(caller: &Caller, account: &Account) -> bool {
    account.owner == caller.viewer.principal
        && caller.viewer.roles.iter().any(|role| role == "workspace_admin")
}

pub(crate) fn paying_account(caller: &Caller) -> Result<Account> {
    own_account(caller)?.filter(|account| manages(caller, account)).ok_or_else(|| {
        Error::forbidden(
            "BILLING_OWNER_REQUIRED",
            "Solo quien abrió el espacio puede gestionar los pagos.",
        )
    })
}

fn pending() -> Error {
    Error::conflict(
        "CHECKOUT_PENDING",
        "Ya hay un pago en curso. Espera un par de minutos y vuelve a mirar.",
    )
}

fn subscribed() -> Error {
    Error::conflict(
        "SUBSCRIPTION_EXISTS",
        "Este espacio ya tiene una suscripción. Gestiónala desde esta página.",
    )
}

fn unchangeable() -> Error {
    Error::conflict(
        "SUBSCRIPTION_NOT_CHANGEABLE",
        "Esta suscripción no se puede cambiar ahora. Mira su estado en Pagos y recibos.",
    )
}

/// Page of Polar where the caller manages receipts, card and cancellation.
pub(crate) async fn portal(caller: &Caller) -> Result<Url> {
    let billing = configured(caller)?;
    let account = paying_account(caller)?;
    let body = json!({"external_customer_id": account.external,
        "return_url": caller.cfg.link("/suscripcion")});
    let answer = billing.ask(Method::POST, "customer-sessions/", &[], Some(&body)).await?;
    let portal: Portal = billing.read("customer-sessions", &answer)?;
    billing.trusted(portal.customer_portal_url.as_deref())
}

/// The product with which a choice is paid.
fn product(billing: &Billing, choice: Choice) -> Result<&str> {
    billing.cfg().product(choice.plan, choice.every).ok_or_else(|| {
        Error::conflict(
            "PLAN_NOT_SOLD",
            format!(
                "El plan {} todavía no se puede pagar {}.",
                choice.plan.name,
                choice.every.label()
            ),
        )
    })
}

/// Address of one thing of Polar. Its identifiers are always of the same shape.
fn place(kind: &str, id: &str) -> Result<String> {
    let id = uuid::Uuid::parse_str(id).map_err(|_| unavailable())?;
    Ok(format!("{kind}/{id}"))
}

fn crowd(caller: &Caller) -> Result<i64> {
    caller.read(|tx| people(tx, tx.tenant()?))
}

/// A plan for fewer people than the workspace has would leave someone outside.
fn roomy(plan: &Plan, crowd: i64) -> Result<()> {
    let most = plan.most(Measure::People);
    if crowd <= most {
        return Ok(());
    }
    let message = format!(
        "El plan {} es para {} y este espacio ya cuenta {crowd}, con las invitaciones pendientes. \
         Quita a quien sobre o elige un plan más grande.",
        plan.name,
        fmt::count(most, "persona", "personas"),
    );
    Err(Error::conflict("PLAN_TOO_SMALL", message))
}

/// Page of Polar where the caller pays. It returns the one already open when there is one.
pub(crate) async fn checkout(caller: &Caller, choice: Choice) -> Result<Url> {
    let billing = configured(caller)?;
    let account = paying_account(caller)?;
    let product = product(billing, choice)?;
    let crowd = crowd(caller)?;
    roomy(choice.plan, crowd)?;
    if !billing.sells(true).await {
        return Err(unavailable());
    }
    let said = billing.said(&account.external, true).await?;
    if said.pending {
        return Err(subscribed());
    }
    let open = match still_open(billing, &account, said.portal).await? {
        Some(open) if open.product_id.as_deref() == Some(product) => open,
        Some(open) => switch(billing, &open, product).await?,
        None => begin(caller, billing, &account, product, crowd).await?,
    };
    if !fits(billing, &account, &open, choice) {
        return Err(unavailable());
    }
    if account.checkout.as_deref() != Some(&open.id) {
        caller.write(|tx| {
            tx.run_one(
                "UPDATE billing_workspace SET checkout_id = ? WHERE tenant_id = ? AND owner_id = ?",
                (&open.id, tx.tenant()?, &account.owner),
                pending,
            )
        })?;
    }
    billing.trusted(open.url.as_deref())
}

/// A payment that was started before and can continue. One that Polar is still processing
/// refuses to start another.
async fn still_open(
    billing: &Billing,
    account: &Account,
    customer: bool,
) -> Result<Option<Checkout>> {
    let mut earlier: Vec<Checkout> = Vec::new();
    if let Some(id) = &account.checkout {
        let answer = billing.ask(Method::GET, &place("checkouts", id)?, &[], None).await?;
        let saved: Checkout = billing.read("checkouts", &answer)?;
        if saved.id != *id {
            return Err(unavailable());
        }
        earlier.push(saved);
    }
    // An attempt whose answer got lost may exist in Polar without being saved here.
    let unsure = earlier.first().is_none_or(|saved| saved.status == "expired");
    if account.attempt.is_some() && unsure {
        let query = [("external_customer_id", account.external.as_str()), ("limit", "100")];
        let answer = billing.ask(Method::GET, "checkouts/", &query, None).await?;
        let recent: Listed<Checkout> = billing.read("checkouts", &answer)?;
        earlier.extend(recent.items);
    }
    for one in earlier {
        if one.external_customer_id.as_deref() != Some(&account.external)
            || one.organization_id.as_deref() != Some(&billing.cfg().organization)
        {
            return Err(unavailable());
        }
        match one.status.as_str() {
            "confirmed" => return Err(pending()),
            "succeeded" if !customer => return Err(pending()),
            "open" => return Ok(Some(one)),
            _ => {}
        }
    }
    Ok(None)
}

/// Puts another plan in a payment that is already open, so that there are never two.
async fn switch(billing: &Billing, open: &Checkout, product: &str) -> Result<Checkout> {
    let body = json!({"product_id": product});
    let place = place("checkouts", &open.id)?;
    let answer = billing.ask(Method::PATCH, &place, &[], Some(&body)).await?;
    if answer.status == 422 {
        return Err(Error::conflict(
            "CHECKOUT_PENDING",
            "Hay un pago abierto con otro plan. Termínalo o espera una hora a que venza.",
        ));
    }
    billing.read("checkouts", &answer)
}

async fn begin(
    caller: &Caller,
    billing: &Billing,
    account: &Account,
    product: &str,
    crowd: i64,
) -> Result<Checkout> {
    // Saved first, so that two clicks or a lost answer cannot open two payments.
    caller.write(|tx| {
        let recent = tx.now() - chrono::TimeDelta::minutes(2);
        tx.run_one(
            "UPDATE billing_workspace SET attempt_at = ?1 WHERE tenant_id = ?2 AND owner_id = ?3
               AND (attempt_at IS NULL OR cpdi_utc_deadline(attempt_at) < cpdi_utc_deadline(?4))",
            (tx.now(), tx.tenant()?, &account.owner, recent),
            pending,
        )
    })?;
    // The chosen one goes first. The others that are large enough let people change their mind.
    let mut products = vec![product];
    products.extend(billing.cfg().offers.iter().filter_map(|offer| {
        let large = matches!(offer.tier, Tier::Plan(plan) if roomy(plan, crowd).is_ok());
        (large && offer.product != product).then_some(offer.product.as_str())
    }));
    let body: Value = json!({
        "products": products,
        "external_customer_id": account.external,
        "customer_email": account.email,
        "allow_discount_codes": false,
        "allow_trial": false,
        "currency": "usd",
        "success_url": caller.cfg.link("/suscripcion?retorno=1"),
        "return_url": caller.cfg.link("/suscripcion"),
    });
    let answer = billing.ask(Method::POST, "checkouts/", &[], Some(&body)).await?;
    billing.read("checkouts", &answer)
}

/// Whether a payment is for this workspace, this product and this price.
fn fits(billing: &Billing, account: &Account, one: &Checkout, choice: Choice) -> bool {
    one.status == "open"
        && one.external_customer_id.as_deref() == Some(&account.external)
        && one.organization_id.as_deref() == Some(&billing.cfg().organization)
        && one.product_id.as_deref() == billing.cfg().product(choice.plan, choice.every)
        && one.amount == Some(choice.plan.usd(choice.every) * 100)
        && one.currency.as_deref() == Some("usd")
}

/// Whether a change starts today, charging the difference, or waits for the period already paid
/// to end. Only a larger plan or a longer period starts today.
pub(crate) fn starts_today(card: &Card, choice: Choice) -> bool {
    let (own, new) = (plans().rank(card.tier.plan()), plans().rank(choice.plan));
    let longer = card.every == Every::Month && choice.every == Every::Year;
    matches!(card.tier, Tier::Plan(_)) && (new > own || new == own && longer)
}

/// The subscription that the caller can change.
pub(crate) async fn changeable(caller: &Caller) -> Result<(Account, Card)> {
    let billing = configured(caller)?;
    let account = paying_account(caller)?;
    let card = billing.said(&account.external, true).await?.card;
    let card = card.filter(|card| card.state == State::Active).ok_or_else(unchangeable)?;
    Ok((account, card))
}

/// Changes the plan of a subscription.
pub(crate) async fn change(caller: &Caller, choice: Choice) -> Result<()> {
    let (account, card) = changeable(caller).await?;
    let same = matches!(card.tier, Tier::Plan(plan) if plan.id == choice.plan.id);
    if card.canceling || same && card.every == choice.every {
        return Err(unchangeable());
    }
    let billing = configured(caller)?;
    let product = product(billing, choice)?;
    roomy(choice.plan, crowd(caller)?)?;
    let when = if starts_today(&card, choice) { "invoice" } else { "next_period" };
    let body = json!({"product_id": product, "proration_behavior": when});
    update(billing, &account, &card, &body).await
}

/// Forgets a change that was waiting for the next period.
pub(crate) async fn stay(caller: &Caller) -> Result<()> {
    let (account, card) = changeable(caller).await?;
    if card.next.is_none() {
        return Ok(());
    }
    update(configured(caller)?, &account, &card, &json!({"pending_update": null})).await
}

/// Renews again a subscription that was going to end.
pub(crate) async fn resume(caller: &Caller) -> Result<()> {
    let (account, card) = changeable(caller).await?;
    if !card.canceling {
        return Ok(());
    }
    update(configured(caller)?, &account, &card, &json!({"cancel_at_period_end": false})).await
}

async fn update(billing: &Billing, account: &Account, card: &Card, body: &Value) -> Result<()> {
    let place = place("subscriptions", &card.id)?;
    let answer = billing.ask(Method::PATCH, &place, &[], Some(body)).await?;
    match answer.status {
        402 => Err(Error::conflict(
            "PAYMENT_FAILED",
            "El pago no pasó y el plan sigue igual. Revisa la tarjeta en Pagos y recibos y vuelve \
             a intentarlo.",
        )),
        403 => Err(unchangeable()),
        409 => Err(Error::conflict(
            "SUBSCRIPTION_LOCKED",
            "Polar está terminando otro cambio. Intenta de nuevo en un minuto.",
        )),
        _ => {
            billing.read::<Value>("subscriptions", &answer)?;
            billing.said(&account.external, true).await?;
            Ok(())
        }
    }
}
