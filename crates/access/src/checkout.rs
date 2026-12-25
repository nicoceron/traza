//! Paying and managing the subscription. Both happen on Polar's own pages; Traza only opens the
//! right one and never charges twice for the same workspace.

use http::Method;
use serde::Deserialize;
use serde_json::{Value, json};
use traza_kit::{Error, Result};
use traza_web::{Caller, Via};
use url::Url;

use crate::billing::{Account, Billing, Listed, PRICE, Status, account, unavailable};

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

#[derive(Deserialize)]
struct Earlier {
    status: String,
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

fn paying_account(caller: &Caller) -> Result<Account> {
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

/// Page of Polar where the caller pays. It returns the one already open when there is one.
pub(crate) async fn checkout(caller: &Caller) -> Result<Url> {
    let billing = configured(caller)?;
    let account = paying_account(caller)?;
    if !billing.sells(true).await {
        return Err(unavailable());
    }
    let standing = billing.standing(&account.external, true).await?;
    if standing.access || standing.status != Status::Inactive {
        return Err(subscribed());
    }
    if standing.portal {
        nothing_alive(billing, &account).await?;
    }
    let open = match still_open(billing, &account, standing.portal).await? {
        Some(open) => open,
        None => begin(caller, billing, &account).await?,
    };
    if !fits(billing, &account, &open) {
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

/// A subscription that failed to renew still exists, and a second one would charge twice.
async fn nothing_alive(billing: &Billing, account: &Account) -> Result<()> {
    let query = [
        ("external_customer_id", account.external.as_str()),
        ("product_id", &billing.cfg().product),
        ("limit", "10"),
    ];
    let answer = billing.ask(Method::GET, "subscriptions/", &query, None).await?;
    let all: Listed<Earlier> = billing.read("subscriptions", &answer)?;
    let over = ["canceled", "incomplete_expired", "trial_ended"];
    if all.items.iter().all(|one| over.contains(&one.status.as_str())) {
        Ok(())
    } else {
        Err(subscribed())
    }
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
        let id = uuid::Uuid::parse_str(id).map_err(|_| unavailable())?.to_string();
        let answer = billing.ask(Method::GET, &format!("checkouts/{id}"), &[], None).await?;
        let saved: Checkout = billing.read("checkouts", &answer)?;
        if saved.id != id {
            return Err(unavailable());
        }
        earlier.push(saved);
    }
    // An attempt whose answer got lost may exist in Polar without being saved here.
    let unsure = earlier.first().is_none_or(|saved| saved.status == "expired");
    if account.attempt.is_some() && unsure {
        let query = [("product_id", billing.cfg().product.as_str()), ("limit", "100")];
        let answer = billing.ask(Method::GET, "checkouts/", &query, None).await?;
        let recent: Listed<Checkout> = billing.read("checkouts", &answer)?;
        let own = |one: &Checkout| one.external_customer_id.as_deref() == Some(&account.external);
        earlier.extend(recent.items.into_iter().filter(own));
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

async fn begin(caller: &Caller, billing: &Billing, account: &Account) -> Result<Checkout> {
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
    let body: Value = json!({
        "products": [billing.cfg().product],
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
fn fits(billing: &Billing, account: &Account, one: &Checkout) -> bool {
    one.status == "open"
        && one.external_customer_id.as_deref() == Some(&account.external)
        && one.organization_id.as_deref() == Some(&billing.cfg().organization)
        && one.product_id.as_deref() == Some(&billing.cfg().product)
        && one.amount == Some(PRICE)
        && one.currency.as_deref() == Some("usd")
}
