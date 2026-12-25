//! Everything this crate reads from the environment. A half-written configuration stops the
//! start, so nobody discovers it by failing to sign in or to pay.

use std::path::Path;

use base64::{Engine, engine::general_purpose::STANDARD};
use traza_db::{Actor, Db};
use traza_kit::{
    Error, Result,
    env::{Secret, secret, text},
};
use traza_net::Partner;
use url::Url;

use crate::{
    operator::Operator,
    plan::{self, Every, Plan, plans, term::Tier},
};

/// The service that proves who people are, with OpenID Connect.
#[derive(Debug, Clone)]
pub struct SignIn {
    /// Exactly as the provider writes it in its own documents.
    pub issuer: String,
    pub client_id: String,
    pub client_secret: Secret,
    /// What people call it, such as `Google`.
    pub name: String,
}

/// A product of the seller account, and what it gives.
#[derive(Debug, Clone)]
pub struct Offer {
    pub product: String,
    pub tier: Tier,
    pub every: Every,
}

/// The payment service of the hosted installation.
#[derive(Debug, Clone)]
pub struct Polar {
    /// Address of its API, ending in `/`.
    pub base: Url,
    pub sandbox: bool,
    pub offers: Vec<Offer>,
    pub organization: String,
    pub token: Secret,
    pub webhook: Secret<Vec<u8>>,
    /// Accepts events forwarded by Polar's command line tool, which carry no version.
    pub forwarded: bool,
}

impl Polar {
    /// What a product gives, when it is one of ours.
    pub(crate) fn sold(&self, product: &str) -> Option<(Tier, Every)> {
        let offer = self.offers.iter().find(|offer| offer.product == product)?;
        Some((offer.tier, offer.every))
    }

    /// The product with which a plan is paid, when it is for sale.
    pub(crate) fn product(&self, plan: &Plan, every: Every) -> Option<&str> {
        let same = |offer: &&Offer| {
            offer.every == every && matches!(offer.tier, Tier::Plan(own) if own.id == plan.id)
        };
        self.offers.iter().find(same).map(|offer| offer.product.as_str())
    }
}

#[derive(Debug, Clone, Default)]
pub struct Settings {
    pub sign_in: Option<SignIn>,
    pub polar: Option<Polar>,
    /// Whoever answers for the service, when it serves the public.
    pub operator: Option<Operator>,
}

impl Settings {
    /// Fails when somebody still has a plan that this installation no longer sells, because it
    /// would leave them without what they pay for.
    pub fn agree(&self, db: &Db) -> Result<()> {
        if self.polar.is_none() {
            return Ok(());
        }
        let used: Vec<String> = db.read(&Actor::system("plans"), |tx| {
            tx.values("SELECT DISTINCT plan FROM billing_term WHERE state <> 'ended'", [])
        })?;
        match used.iter().find(|id| Tier::parse(id).is_none()) {
            None => Ok(()),
            Some(id) => Err(wrong(
                "PLANS_INVALID",
                format!(
                    "Hay espacios con el plan {id}, y no está entre los planes. Devuélvelo antes de abrir Traza."
                ),
            )),
        }
    }
}

/// Reads and checks the configuration of an installation that people open at `origin`. With
/// `mail` they can also enter with a link to their mailbox.
pub fn settings(origin: &Url, mail: bool) -> Result<Settings> {
    if let Some(path) = text("TRAZA_PLANS") {
        plan::from_file(Path::new(&path))?;
    }
    let sign_in = sign_in(origin)?;
    let polar = polar()?;
    if polar.is_some() && sign_in.is_none() && !mail {
        return Err(wrong(
            "BILLING_CONFIG_INVALID",
            "Los pagos necesitan que la gente inicie sesión. Configura TRAZA_OIDC_ISSUER o TRAZA_SMTP.",
        ));
    }
    let operator = match text("TRAZA_OPERATOR") {
        Some(path) => Some(Operator::from_file(Path::new(&path))?),
        None => polar.is_some().then(Operator::usual),
    };
    Ok(Settings { sign_in, polar, operator })
}

fn sign_in(origin: &Url) -> Result<Option<SignIn>> {
    let names = ["TRAZA_OIDC_ISSUER", "TRAZA_OIDC_CLIENT_ID", "TRAZA_OIDC_CLIENT_SECRET"];
    let (issuer, client_id) = (text(names[0]), text(names[1]));
    let client_secret = secret(names[2], 16)?;
    let missing: Vec<_> = [issuer.is_none(), client_id.is_none(), client_secret.is_none()]
        .into_iter()
        .zip(names)
        .filter_map(|(missing, name)| missing.then_some(name))
        .collect();
    let (Some(issuer), Some(client_id), Some(client_secret)) = (issuer, client_id, client_secret)
    else {
        if missing.len() == names.len() {
            return Ok(None);
        }
        return Err(wrong(
            "OIDC_CONFIGURATION_INCOMPLETE",
            format!("Falta {} para que la gente inicie sesión.", missing.join(" y ")),
        ));
    };
    let address = Url::parse(&issuer).ok().filter(Partner::accepts);
    let address = address.filter(|url| url.query().is_none()).ok_or_else(|| {
        wrong(
            "OIDC_URL_INVALID",
            "TRAZA_OIDC_ISSUER debe ser una dirección completa que empiece por https.",
        )
    })?;
    if origin.scheme() != "https" && !Partner::is_loopback(origin) {
        return Err(wrong(
            "OIDC_HTTPS_REQUIRED",
            "Para iniciar sesión con un proveedor, la dirección pública debe empezar por https.",
        ));
    }
    let host = address.host_str().unwrap_or_default();
    let known = if host == "accounts.google.com" { "Google" } else { host };
    let name = text("TRAZA_OIDC_NAME").unwrap_or_else(|| known.to_owned());
    Ok(Some(SignIn { issuer, client_id, client_secret, name }))
}

fn polar() -> Result<Option<Polar>> {
    let Some(environment) = text("TRAZA_POLAR_ENVIRONMENT") else { return Ok(None) };
    let sandbox = match environment.as_str() {
        "sandbox" => true,
        "production" => false,
        _ => {
            return Err(wrong(
                "BILLING_CONFIG_INVALID",
                "TRAZA_POLAR_ENVIRONMENT debe ser sandbox o production.",
            ));
        }
    };
    let public =
        if sandbox { "https://sandbox-api.polar.sh/v1/" } else { "https://api.polar.sh/v1/" };
    // Only a stand-in on this computer may take the place of the real service.
    let base = match text("TRAZA_POLAR_URL") {
        None => Url::parse(public).ok(),
        Some(other) => Url::parse(&other).ok().filter(|url| {
            Partner::accepts(url) && Partner::is_loopback(url) && url.path().ends_with('/')
        }),
    };
    let base = base.ok_or_else(|| {
        wrong("BILLING_CONFIG_INVALID", "TRAZA_POLAR_URL solo puede apuntar a este computador.")
    })?;
    let webhook = required_secret("TRAZA_POLAR_WEBHOOK")?;
    let encoded = webhook.expose().strip_prefix("whsec_").unwrap_or(webhook.expose());
    let key = STANDARD.decode(encoded).ok().filter(|key| key.len() >= 16).ok_or_else(|| {
        wrong(
            "BILLING_SECRET_INVALID",
            "TRAZA_POLAR_WEBHOOK debe ser whsec_ seguido de la clave en base64.",
        )
    })?;
    Ok(Some(Polar {
        base,
        sandbox,
        offers: offers()?,
        organization: uuid("TRAZA_POLAR_ORGANIZATION")?,
        token: required_secret("TRAZA_POLAR_TOKEN")?,
        webhook: Secret::new(key),
        forwarded: sandbox
            && text("TRAZA_ENVIRONMENT").as_deref() == Some("development")
            && text("TRAZA_POLAR_CLI").as_deref() == Some("1"),
    }))
}

/// The products of the seller account, written as `equipo.month=<id>,equipo.year=<id>`. A plan
/// that is not written cannot be paid. `TRAZA_POLAR_PRODUCT` names the only product that existed
/// before there were plans, so that whoever has it keeps it.
fn offers() -> Result<Vec<Offer>> {
    let missing = "Falta TRAZA_POLAR_PRODUCTS con el producto de Polar de cada plan, como \
                   equipo.month=<identificador>,equipo.year=<identificador>.";
    let written =
        text("TRAZA_POLAR_PRODUCTS").ok_or_else(|| wrong("BILLING_CONFIG_INVALID", missing))?;
    let mut offers = Vec::new();
    for one in written.split(',').map(str::trim).filter(|one| !one.is_empty()) {
        offers.push(offer(one).ok_or_else(|| {
            let message = format!("TRAZA_POLAR_PRODUCTS no se entiende en «{one}». Escribe plan.month=<identificador> o plan.year=<identificador>.");
            wrong("BILLING_CONFIG_INVALID", message)
        })?);
    }
    if text("TRAZA_POLAR_PRODUCT").is_some() {
        let product = uuid("TRAZA_POLAR_PRODUCT")?;
        offers.push(Offer { product, tier: Tier::Before, every: Every::Month });
    }
    let repeated = offers
        .iter()
        .enumerate()
        .any(|(place, one)| offers[..place].iter().any(|other| other.product == one.product));
    if repeated || offers.is_empty() {
        let message = "TRAZA_POLAR_PRODUCTS necesita un producto distinto para cada plan.";
        return Err(wrong("BILLING_CONFIG_INVALID", message));
    }
    Ok(offers)
}

fn offer(written: &str) -> Option<Offer> {
    let (name, product) = written.split_once('=')?;
    let (plan, every) = name.trim().split_once('.')?;
    let product = uuid::Uuid::parse_str(product.trim()).ok()?.to_string();
    Some(Offer { product, tier: Tier::Plan(plans().find(plan)?), every: Every::parse(every)? })
}

fn wrong(code: &'static str, message: impl Into<std::borrow::Cow<'static, str>>) -> Error {
    Error::invalid(code, message)
}

fn uuid(name: &'static str) -> Result<String> {
    text(name)
        .and_then(|value| uuid::Uuid::parse_str(&value).ok())
        .map(|id| id.to_string())
        .ok_or_else(|| {
            wrong("BILLING_CONFIG_INVALID", format!("{name} debe ser el identificador de Polar."))
        })
}

fn required_secret(name: &'static str) -> Result<Secret> {
    secret(name, 24)?
        .ok_or_else(|| wrong("BILLING_CONFIG_INVALID", format!("Falta {name} para recibir pagos.")))
}
