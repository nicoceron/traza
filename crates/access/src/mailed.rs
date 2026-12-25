//! Entering with a link that arrives by email. Whoever opens it proves that the mailbox is
//! theirs, so it opens what any account with that address would.

use std::time::Duration;

use chrono::TimeDelta;
use traza_db::{Actor, Pepper, Tx};
use traza_kit::{At, Error, Result, Str, canonical, sha256};
use traza_mail::{Kind, Letter, Order, mailer};
use traza_web::{App, Req, limits::SlidingWindow};

use crate::{
    billing::Billing,
    invites,
    login::{self, Arrival, Start, Wish},
    members::{Email, Identity},
};

/// Minutes that a link lasts.
pub(crate) const MINUTES: i64 = 15;

/// Links that can be asked for in an hour: from one place, for one mailbox and in the whole
/// installation. Without them anybody could fill the mailbox of somebody else.
pub(crate) struct Limits {
    place: SlidingWindow,
    mailbox: SlidingWindow,
    all: SlidingWindow,
}

impl Default for Limits {
    fn default() -> Self {
        let hourly = |limit| SlidingWindow::new(limit, Duration::from_secs(3600));
        Self { place: hourly(60), mailbox: hourly(6), all: hourly(1000) }
    }
}

impl Limits {
    pub fn admit(&self, email: &Email) -> Result<()> {
        let place = Req::current().map(|req| req.visitor.clone()).unwrap_or_default();
        let windows = [(&self.mailbox, email.as_str()), (&self.place, &place), (&self.all, "")];
        for (window, key) in windows {
            window.admit(key).map_err(|wait| {
                let minutes = wait.as_secs().div_ceil(60).max(1);
                Error::rate_limited(
                    "MAILED_LINKS_LIMIT",
                    format!("Ya pediste varios enlaces. Busca el último en tu correo, o pide otro en {minutes} minutos."),
                )
                .on("correo")
            })?;
        }
        Ok(())
    }
}

pub(crate) fn unavailable() -> Error {
    Error::unavailable("MAIL_UNAVAILABLE", "Esta instalación no envía correos.")
}

fn expired() -> Error {
    Error::unauthorized(
        "MAILED_LINK_INVALID",
        "El enlace venció o ya se usó. Escribe tu correo y te mandamos otro.",
    )
}

/// Whether anybody can open a workspace here, and so any address gets its link.
pub(crate) fn open_door(app: &App) -> bool {
    app.find::<Billing>().is_some()
}

/// Sends a link to enter. Where people come by invitation, an address that nobody expects gets
/// nothing. Whoever asked reads the same in both cases, so nobody learns who works here.
pub(crate) fn ask(app: &App, email: &Email, start: Start, trace: &str) -> Result<()> {
    let mailer = mailer(app).ok_or_else(unavailable)?;
    app.get::<Limits>().admit(email)?;
    let wish = start.wish(app)?;
    let token = Pepper::token();
    app.db.write(&Actor::public(trace), |tx| {
        let until = tx.now() + TimeDelta::minutes(MINUTES);
        tx.run(
            "INSERT INTO identity_mailed_link VALUES (?, ?, ?, ?, ?)",
            (sha256(&token), email.as_str(), canonical(&wish), tx.now(), until),
        )?;
        if !open_door(app) && !expected(tx, email)? {
            return Ok(());
        }
        let link = app.cfg.link(&format!("/entrar?correo={token}"));
        let order = Order {
            kind: Kind::Entry,
            to: email.as_str(),
            about: format!("entry:{}", sha256(&token)),
            until,
            tenant: None,
        };
        mailer.queue(tx, &order, &letter(email, link)).map(|_| ())
    })
}

fn letter(email: &Email, link: String) -> Letter {
    Letter::new("Tu enlace para entrar a Traza")
        .text(format!(
            "Con este botón entras como {email}. Sirve una sola vez y vence en {MINUTES} minutos."
        ))
        .button("Entrar a Traza", link)
        .because("Te escribimos porque alguien puso este correo para entrar a Traza. Si no fuiste tú, no tienes que hacer nada.")
}

/// Whether somebody with that address works here or was invited.
fn expected(tx: &Tx, email: &Email) -> Result<bool> {
    tx.exists(
        "SELECT 1 FROM identity_membership m JOIN identity_principal p USING (principal_id)
         WHERE m.email = ?1 AND p.active = 1
         UNION ALL
         SELECT 1 FROM identity_invite WHERE email = ?1 AND accepted_at IS NULL
           AND revoked_at IS NULL AND cpdi_utc_deadline(expires_at) > cpdi_utc_deadline(?2)",
        (email.as_str(), tx.now()),
    )
}

/// What the link of a mailbox opens, before it is used.
pub(crate) struct Seen {
    pub email: String,
    /// Somebody who accepts an invitation says how the team will see them.
    pub invited: bool,
}

pub(crate) fn preview(tx: &Tx, token: &str) -> Result<Seen> {
    let found = tx.one(
        "SELECT email, wish_json, expires_at FROM identity_mailed_link WHERE token_hash = ?",
        [sha256(token)],
        |row| Ok((row.get(0)?, row.get::<_, String>(1)?, row.get::<_, At>(2)?)),
    )?;
    let (email, wish, _) =
        found.filter(|(_, _, expires)| *expires > tx.now()).ok_or_else(expired)?;
    let wish: Wish = serde_json::from_str(&wish).map_err(Error::internal)?;
    Ok(Seen { email, invited: wish.invite.is_some() })
}

/// Uses a link. It works once.
pub(crate) fn enter(
    tx: &Tx,
    token: &str,
    name: Option<&Str<1, 120>>,
    earlier: Option<&str>,
) -> Result<Arrival> {
    let used = tx.one(
        "DELETE FROM identity_mailed_link WHERE token_hash = ?
           AND cpdi_utc_deadline(expires_at) > cpdi_utc_deadline(?) RETURNING email, wish_json",
        (sha256(token), tx.now()),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
    )?;
    let (email, wish) = used.ok_or_else(expired)?;
    let wish: Wish = serde_json::from_str(&wish).map_err(Error::internal)?;
    let identity = Identity::mailed(&email, name.map(ToString::to_string));
    login::settle(tx, identity, wish, earlier)
}

/// Accepts an invitation that arrived by email.
pub(crate) fn accept(
    tx: &Tx,
    token: &str,
    name: &Str<1, 120>,
    earlier: Option<&str>,
) -> Result<Arrival> {
    let (identity, principal, tenant) = invites::accept_mailed(tx, token, name)?;
    login::inside(tx, &identity, (&principal, &tenant), None, earlier)
}
