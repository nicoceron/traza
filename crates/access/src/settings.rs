//! Everything this crate reads from the environment. A half-written configuration stops the
//! start, so nobody discovers it by failing to sign in or to pay.
//!
//! Every `TRAZA_…` name is also accepted as `CPDI_…`, as installations wrote it before. A secret
//! may come from the variable itself or from the file that the same name plus `_FILE` points to.

use std::{fmt, path::Path};

use base64::{Engine, engine::general_purpose::STANDARD};
use traza_kit::{Error, Result};
use traza_net::Partner;
use url::Url;

/// A value that must never reach a log, an error or a page.
#[derive(Clone)]
pub struct Secret<T = String>(T);

impl<T> fmt::Debug for Secret<T> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("(secreto)")
    }
}

impl<T> Secret<T> {
    pub(crate) fn expose(&self) -> &T {
        &self.0
    }
}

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

/// The payment service of the hosted installation.
#[derive(Debug, Clone)]
pub struct Polar {
    /// Address of its API, ending in `/`.
    pub base: Url,
    pub sandbox: bool,
    pub product: String,
    pub organization: String,
    pub token: Secret,
    pub webhook: Secret<Vec<u8>>,
    /// Accepts events forwarded by Polar's command line tool, which carry no version.
    pub forwarded: bool,
}

#[derive(Debug, Clone, Default)]
pub struct Settings {
    pub sign_in: Option<SignIn>,
    pub polar: Option<Polar>,
}

/// Reads and checks the configuration of an installation that people open at `origin`.
pub fn settings(origin: &Url) -> Result<Settings> {
    let sign_in = sign_in(origin)?;
    let polar = polar()?;
    if polar.is_some() && sign_in.is_none() {
        return Err(wrong(
            "BILLING_CONFIG_INVALID",
            "Los pagos necesitan que la gente inicie sesión. Configura TRAZA_OIDC_ISSUER.",
        ));
    }
    Ok(Settings { sign_in, polar })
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
        product: uuid("TRAZA_POLAR_PRODUCT")?,
        organization: uuid("TRAZA_POLAR_ORGANIZATION")?,
        token: required_secret("TRAZA_POLAR_TOKEN")?,
        webhook: Secret(key),
        forwarded: sandbox
            && text("TRAZA_ENVIRONMENT").as_deref() == Some("development")
            && text("TRAZA_POLAR_CLI").as_deref() == Some("1"),
    }))
}

fn wrong(code: &'static str, message: impl Into<std::borrow::Cow<'static, str>>) -> Error {
    Error::invalid(code, message)
}

fn text(name: &str) -> Option<String> {
    [name.to_owned(), name.replacen("TRAZA_", "CPDI_", 1)]
        .iter()
        .filter_map(|name| std::env::var(name).ok())
        .map(|value| value.trim().to_owned())
        .find(|value| !value.is_empty())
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

fn secret(name: &str, shortest: usize) -> Result<Option<Secret>> {
    let value = match text(&format!("{name}_FILE")) {
        Some(path) => Some(private_file(name, Path::new(&path))?),
        None => text(name),
    };
    let Some(value) = value else { return Ok(None) };
    if value.chars().count() < shortest || value.chars().any(char::is_control) {
        return Err(wrong(
            "SECRET_INVALID",
            format!("{name} es demasiado corta o tiene caracteres que no van en una clave."),
        ));
    }
    Ok(Some(Secret(value)))
}

/// Reads a file that only its owner can open.
fn private_file(name: &str, path: &Path) -> Result<String> {
    let refused = || {
        wrong(
            "SECRET_FILE_INVALID",
            format!(
                "{name}_FILE debe ser la ruta completa de un archivo que solo su dueño pueda leer."
            ),
        )
    };
    let about = std::fs::symlink_metadata(path).map_err(|_| refused())?;
    if !path.is_absolute() || !about.is_file() || !closed(&about) {
        return Err(refused());
    }
    Ok(std::fs::read_to_string(path).map_err(|_| refused())?.trim().to_owned())
}

#[cfg(unix)]
fn closed(about: &std::fs::Metadata) -> bool {
    std::os::unix::fs::PermissionsExt::mode(&about.permissions()) & 0o077 == 0
}

#[cfg(not(unix))]
fn closed(_: &std::fs::Metadata) -> bool {
    true
}
