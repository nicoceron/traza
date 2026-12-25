//! Hands letters to the mail service. A log line names a letter and what came of it, and never
//! who it is for.

use std::time::Duration;

use lettre::{
    Address, AsyncSmtpTransport, AsyncTransport, Message, Tokio1Executor,
    message::{
        Mailbox, MultiPart,
        header::{HeaderName, HeaderValue},
    },
    transport::smtp::{
        authentication::Credentials,
        client::{Tls, TlsParameters},
        extension::ClientId,
    },
};
use tokio::time::timeout;
use traza_kit::{Error, Result, choice};

use crate::{
    letter::Letter,
    look,
    settings::{Lock, Settings},
};

/// How long the service may take with one letter.
const PATIENCE: Duration = Duration::from_secs(25);

choice! {
    /// Why a letter did not go, in the words of whoever administers the installation.
    pub enum Trouble {
        Silent = "silent" => "El servicio de correo no respondió.",
        Login = "login" => "El servicio de correo no aceptó el usuario o la clave.",
        Busy = "busy" => "El servicio de correo pidió esperar. Puede ser el límite de envíos del día.",
        Refused = "refused" => "El servicio de correo rechazó el mensaje o la dirección.",
        Address = "address" => "La dirección está mal escrita.",
        Late = "late" => "No salió a tiempo y ya no servía.",
    }
}

pub(crate) struct Refusal {
    pub trouble: Trouble,
    /// Trying later can work.
    pub again: bool,
}

pub(crate) struct Post {
    transport: AsyncSmtpTransport<Tokio1Executor>,
    from: Mailbox,
    reply: Option<Mailbox>,
}

impl Post {
    pub fn new(settings: Settings) -> Result<Self> {
        let Settings { host, port, lock, login, from, reply } = settings;
        let encrypted = || TlsParameters::new(host.clone()).map_err(Error::internal);
        let tls = match lock {
            Lock::Whole => Tls::Wrapper(encrypted()?),
            Lock::Upgraded => Tls::Required(encrypted()?),
            Lock::Open => Tls::None,
        };
        // It introduces itself with the domain of its letters, and not with the name of this
        // computer.
        let name = ClientId::Domain(from.email.domain().to_owned());
        let mut builder = AsyncSmtpTransport::<Tokio1Executor>::builder_dangerous(host)
            .port(port)
            .tls(tls)
            .hello_name(name)
            .timeout(Some(PATIENCE));
        if let Some((user, password)) = login {
            builder = builder.credentials(Credentials::new(user, password.expose().clone()));
        }
        Ok(Self { transport: builder.build(), from, reply })
    }

    pub fn from(&self) -> String {
        self.from.to_string()
    }

    /// Sends a letter. `id` makes two copies of the same one recognizable as one.
    pub async fn send(
        &self,
        id: &str,
        to: &str,
        letter: &Letter,
    ) -> std::result::Result<(), Refusal> {
        let address: Address =
            to.parse().map_err(|_| Refusal { trouble: Trouble::Address, again: false })?;
        let message = self.message(id, address, letter).map_err(|error| {
            tracing::error!(letter = id, %error, "letter not written");
            Refusal { trouble: Trouble::Refused, again: false }
        })?;
        // The connection has its own patience for each step. This one is for all of them together.
        match timeout(PATIENCE * 2, self.transport.send(message)).await {
            Ok(Ok(_)) => {
                tracing::info!(letter = id, "letter sent");
                Ok(())
            }
            Ok(Err(error)) => {
                let refusal = refusal(&error);
                let status = error.status().map(|code| code.to_string());
                let trouble = refusal.trouble.as_str();
                tracing::warn!(letter = id, status, trouble, "letter not sent");
                Err(refusal)
            }
            Err(_) => {
                tracing::warn!(letter = id, "the mail service took too long");
                Err(Refusal { trouble: Trouble::Silent, again: true })
            }
        }
    }

    fn message(
        &self,
        id: &str,
        to: Address,
        letter: &Letter,
    ) -> std::result::Result<Message, lettre::error::Error> {
        let raw = |name: &'static str, value: &str| {
            HeaderValue::new(HeaderName::new_from_ascii_str(name), value.to_owned())
        };
        let mut message = Message::builder()
            .from(self.from.clone())
            .to(Mailbox::new(None, to))
            .subject(letter.subject.as_str())
            .message_id(Some(format!("<{id}@{}>", self.from.email.domain())))
            .raw_header(raw("Auto-Submitted", "auto-generated"));
        if let Some(reply) = &self.reply {
            message = message.reply_to(reply.clone());
        }
        if let Some(stop) = &letter.stop {
            message = message
                .raw_header(raw("List-Unsubscribe", &format!("<{stop}>")))
                .raw_header(raw("List-Unsubscribe-Post", "List-Unsubscribe=One-Click"));
        }
        message
            .multipart(MultiPart::alternative_plain_html(look::plain(letter), look::page(letter)))
    }
}

fn refusal(error: &lettre::transport::smtp::Error) -> Refusal {
    let code = error.status().map(u16::from).unwrap_or_default();
    let (trouble, again) = match code {
        // The letter is fine. What fails is how this installation introduces itself.
        530 | 534 | 535 | 538 => (Trouble::Login, true),
        400..=499 => (Trouble::Busy, true),
        500..=599 => (Trouble::Refused, false),
        _ => (Trouble::Silent, true),
    };
    Refusal { trouble, again }
}
