//! How this installation sends email. A half-written configuration stops the start, so nobody
//! discovers it by waiting for a letter that never comes.

use lettre::message::Mailbox;
use traza_kit::{
    Error, Result,
    env::{Secret, secret, text},
};
use url::Url;

/// How the connection with the service is protected.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Lock {
    /// Encrypted from the first byte.
    Whole,
    /// Encrypted before anything that matters is said.
    Upgraded,
    /// Not encrypted, which only a stand-in inside this computer may use.
    Open,
}

#[derive(Debug, Clone)]
pub struct Settings {
    pub(crate) host: String,
    pub(crate) port: u16,
    pub(crate) lock: Lock,
    pub(crate) login: Option<(String, Secret)>,
    pub(crate) from: Mailbox,
    pub(crate) reply: Option<Mailbox>,
}

fn wrong(message: impl Into<std::borrow::Cow<'static, str>>) -> Error {
    Error::invalid("MAIL_CONFIGURATION_INVALID", message)
}

/// Whether an address stays inside this computer.
fn here(host: Option<&str>) -> bool {
    matches!(host, Some("localhost" | "127.0.0.1" | "[::1]"))
}

/// Reads and checks how an installation that people open at `origin` sends email.
pub fn settings(origin: &Url) -> Result<Option<Settings>> {
    let password = secret("TRAZA_SMTP_PASSWORD", 8)?;
    let (user, from) = (text("TRAZA_SMTP_USER"), text("TRAZA_MAIL_FROM"));
    let Some(server) = text("TRAZA_SMTP") else {
        if password.is_some() || user.is_some() || from.is_some() {
            return Err(wrong(
                "Falta TRAZA_SMTP para enviar correos. Escríbelo como smtps://servidor:465.",
            ));
        }
        return Ok(None);
    };
    let url = Url::parse(&server).ok().filter(|url| {
        url.username().is_empty()
            && url.password().is_none()
            && url.host_str().is_some_and(|host| !host.is_empty())
            && matches!(url.path(), "" | "/")
            && url.query().is_none()
    });
    let url = url.ok_or_else(|| {
        wrong("TRAZA_SMTP va como smtps://servidor:465. El usuario y la clave van en TRAZA_SMTP_USER y TRAZA_SMTP_PASSWORD.")
    })?;
    let inside = here(url.host_str());
    let (lock, usual) = match url.scheme() {
        "smtps" => (Lock::Whole, 465),
        "smtp" if inside => (Lock::Open, 25),
        "smtp" => (Lock::Upgraded, 587),
        _ => return Err(wrong("TRAZA_SMTP debe empezar por smtps:// o por smtp://.")),
    };
    if text("TRAZA_REROUTE").is_some() && !inside {
        return Err(wrong("Con TRAZA_REROUTE, TRAZA_SMTP solo puede apuntar a este computador."));
    }
    // A link that opens a door never travels in the clear.
    if origin.scheme() != "https" && !here(origin.host_str()) {
        return Err(wrong(
            "Para mandar enlaces por correo, la dirección pública debe empezar por https.",
        ));
    }
    let login = match (user, password) {
        (Some(user), Some(password)) => Some((user, password)),
        (None, None) => None,
        (None, _) => return Err(wrong("Falta TRAZA_SMTP_USER para enviar correos.")),
        (_, None) => return Err(wrong("Falta TRAZA_SMTP_PASSWORD para enviar correos.")),
    };
    let from = from
        .ok_or_else(|| wrong("Falta TRAZA_MAIL_FROM, como Traza <avisos@tuempresa.co>."))
        .and_then(|text| mailbox("TRAZA_MAIL_FROM", &text))?;
    let reply = text("TRAZA_MAIL_REPLY");
    Ok(Some(Settings {
        host: url.host_str().unwrap_or_default().trim_matches(['[', ']']).to_owned(),
        port: url.port().unwrap_or(usual),
        lock,
        login,
        from,
        reply: reply.map(|text| mailbox("TRAZA_MAIL_REPLY", &text)).transpose()?,
    }))
}

fn mailbox(name: &str, text: &str) -> Result<Mailbox> {
    text.parse().map_err(|_| wrong(format!("{name} va como Traza <avisos@tuempresa.co>.")))
}
