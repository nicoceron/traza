//! What each person of a workspace receives by email, and at which address.

use chrono::TimeDelta;
use serde::Deserialize;
use traza_db::{Pepper, Row, Tx, rusqlite};
use traza_kit::{Error, Result, choice, sha256, unchecked};
use traza_mail::{Kind, Letter, Order, mailer};
use traza_web::App;

use crate::{members::Email, workspace};

/// Hours to confirm an address.
const CONFIRMING: i64 = 24;

choice! {
    /// Letters that somebody can stop. The words travel in the address that stops them.
    pub enum What {
        News = "novedades" => "las novedades de lo que sigues",
        Account = "cuenta" => "los avisos sobre el plan",
    }
}

/// Somebody who can be written to.
#[derive(Debug, Clone)]
pub struct Reader {
    pub principal: String,
    pub address: String,
    /// The days when something they follow changes.
    pub news: bool,
    /// On Mondays, what was checked although nothing changed.
    pub weekly: bool,
    /// The plan and its limits.
    pub account: bool,
    /// Hour of the day from which the news arrive.
    pub hour: i64,
    /// Whether they administer the workspace.
    pub admin: bool,
    stop: String,
}

impl Reader {
    fn read(row: &Row<'_>) -> rusqlite::Result<Self> {
        Ok(Self {
            principal: row.get(0)?,
            address: row.get(1)?,
            news: row.get(2)?,
            weekly: row.get(3)?,
            account: row.get(4)?,
            hour: row.get(5)?,
            stop: row.get(6)?,
            admin: row.get(7)?,
        })
    }

    /// Address that stops letters like the one that carries it, without entering Traza.
    pub fn stop_link(&self, app: &App, what: What) -> String {
        app.cfg.link(&format!("/correos/parar?de={}&que={what}", self.stop))
    }
}

/// People who can enter today. Who enters with their own address is written to there.
const PEOPLE: &str = "FROM identity_principal p
     LEFT JOIN identity_membership m ON m.principal_id = p.principal_id
     LEFT JOIN mail_reader r ON r.tenant_id = p.tenant_id AND r.principal_id = p.principal_id
     WHERE p.tenant_id = ?1 AND p.principal_type = 'user' AND p.active = 1";

/// The people of the workspace of this transaction who have an address. It writes down how to
/// stop the letters of those who never got one, so it needs a transaction that writes.
pub fn readers(tx: &Tx) -> Result<Vec<Reader>> {
    let tenant = tx.tenant()?;
    let new: Vec<String> = tx.values(
        &format!("SELECT p.principal_id {PEOPLE} AND m.email IS NOT NULL AND r.stop_token IS NULL"),
        [tenant],
    )?;
    for principal in new {
        begin(tx, &principal)?;
    }
    let sql = format!(
        "SELECT p.principal_id, COALESCE(m.email, r.address), r.news, r.weekly, r.account, r.hour,
            r.stop_token, COALESCE(m.role = 'workspace_admin', 0)
         {PEOPLE} AND COALESCE(m.email, r.address) IS NOT NULL ORDER BY p.created_at, p.principal_id"
    );
    tx.all(&sql, [tenant], Reader::read)
}

/// The same for one of them.
pub fn reader(tx: &Tx, principal: &str) -> Result<Option<Reader>> {
    Ok(readers(tx)?.into_iter().find(|reader| reader.principal == principal))
}

fn begin(tx: &Tx, principal: &str) -> Result<()> {
    tx.run(
        "INSERT INTO mail_reader (tenant_id, principal_id, stop_token, updated_at)
         VALUES (?, ?, ?, ?) ON CONFLICT(tenant_id, principal_id) DO NOTHING",
        (tx.tenant()?, principal, Pepper::token(), tx.now()),
    )?;
    Ok(())
}

/// What a person chose, as their page shows it.
pub(crate) struct Wants {
    /// The address they enter with, which cannot be another one.
    pub own: Option<String>,
    /// The one they confirmed, for whoever enters without any.
    pub confirmed: Option<String>,
    /// One that waits to be confirmed.
    pub asked: Option<String>,
    pub news: bool,
    pub weekly: bool,
    pub account: bool,
    pub hour: i64,
}

impl Wants {
    pub fn address(&self) -> Option<&str> {
        self.own.as_deref().or(self.confirmed.as_deref())
    }
}

/// What the person of this transaction chose.
pub(crate) fn wants(tx: &Tx) -> Result<Wants> {
    let sql = format!(
        "SELECT m.email, r.address, CASE WHEN cpdi_utc_deadline(r.asked_until) >
              cpdi_utc_deadline(?3) THEN r.asked END,
            COALESCE(r.news, 1), COALESCE(r.weekly, 1), COALESCE(r.account, 1),
            COALESCE(r.hour, 7)
         {PEOPLE} AND p.principal_id = ?2"
    );
    let found = tx.one(&sql, (tx.tenant()?, tx.principal_id()?, tx.now()), |row| {
        Ok(Wants {
            own: row.get(0)?,
            confirmed: row.get(1)?,
            asked: row.get(2)?,
            news: row.get(3)?,
            weekly: row.get(4)?,
            account: row.get(5)?,
            hour: row.get(6)?,
        })
    })?;
    found.ok_or_else(crate::members::missing)
}

/// Where and from which hour the news of what a person follows arrive.
pub struct Reach {
    /// Nobody can write to them without one.
    pub address: Option<String>,
    pub news: bool,
    pub hour: i64,
}

/// The same for the person of this transaction, as things stand.
pub fn reach(tx: &Tx) -> Result<Reach> {
    let wants = wants(tx)?;
    Ok(Reach { address: wants.address().map(Into::into), news: wants.news, hour: wants.hour })
}

/// What a person wants to receive. A box that is not ticked does not arrive.
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields, default)]
#[derive(Default)]
pub(crate) struct Pick {
    news: bool,
    weekly: bool,
    account: bool,
    /// Whether they were asked about the plan. Only whoever administers one is.
    plan: bool,
    hour: Option<i64>,
}
unchecked!(Pick);

pub(crate) fn save(tx: &Tx, pick: &Pick) -> Result<()> {
    begin(tx, tx.principal_id()?)?;
    tx.run(
        "UPDATE mail_reader SET news = ?, weekly = ?, account = COALESCE(?, account),
            hour = COALESCE(?, hour), updated_at = ? WHERE tenant_id = ? AND principal_id = ?",
        (
            pick.news,
            pick.weekly,
            pick.plan.then_some(pick.account),
            pick.hour.map(|hour| hour.clamp(0, 23)),
            tx.now(),
            tx.tenant()?,
            tx.principal_id()?,
        ),
    )?;
    Ok(())
}

/// Sends a link to an address, to be sure that whoever wants letters there reads it.
pub(crate) fn ask(tx: &Tx, app: &App, address: &Email) -> Result<()> {
    let mailer = mailer(app).ok_or_else(crate::mailed::unavailable)?;
    let (tenant, principal) = (tx.tenant()?, tx.principal_id()?);
    if wants(tx)?.own.is_some() {
        return Err(Error::conflict(
            "MAIL_ADDRESS_FIXED",
            "Te escribimos al correo con el que entras.",
        ));
    }
    begin(tx, principal)?;
    let (token, until) = (Pepper::token(), tx.now() + TimeDelta::hours(CONFIRMING));
    tx.run(
        "UPDATE mail_reader SET asked = ?, asked_hash = ?, asked_until = ?, updated_at = ?
         WHERE tenant_id = ? AND principal_id = ?",
        (address.as_str(), sha256(&token), until, tx.now(), tenant, principal),
    )?;
    let letter = Letter::new("Confirma que quieres recibir correos de Traza")
        .text(format!("Con este botón los avisos de Traza llegan a {address}. Vence mañana."))
        .button("Confirmar este correo", app.cfg.link(&format!("/correos/confirmar?enlace={token}")))
        .because("Te escribimos porque alguien puso este correo en los ajustes de Traza. Si no fuiste tú, no tienes que hacer nada.");
    let about = format!("address:{}", sha256(&token));
    let order =
        Order { kind: Kind::Address, to: address.as_str(), about, until, tenant: Some(tenant) };
    mailer.queue(tx, &order, &letter)?;
    Ok(())
}

fn expired() -> Error {
    Error::unauthorized(
        "MAIL_ADDRESS_LINK_INVALID",
        "El enlace venció o ya se usó. Pide otro desde Ajustes, Correos.",
    )
}

/// The address that a link confirms.
pub(crate) fn preview(tx: &Tx, token: &str) -> Result<String> {
    let sql = "SELECT asked FROM mail_reader WHERE asked_hash = ?
                 AND cpdi_utc_deadline(asked_until) > cpdi_utc_deadline(?)";
    tx.value(sql, (sha256(token), tx.now()))?.ok_or_else(expired)
}

pub(crate) fn confirm(tx: &Tx, token: &str) -> Result<String> {
    let address = preview(tx, token)?;
    tx.run(
        "UPDATE mail_reader SET address = asked, asked = NULL, asked_hash = NULL,
            asked_until = NULL, updated_at = ? WHERE asked_hash = ?",
        (tx.now(), sha256(token)),
    )?;
    Ok(address)
}

/// Stops the letters of one kind for whoever got one. Without `now` it only says of which
/// workspace they are.
pub(crate) fn stop(tx: &Tx, token: &str, what: What, now: bool) -> Result<String> {
    let sql = "SELECT tenant_id FROM mail_reader WHERE stop_token = ?";
    let tenant: String = tx.value(sql, [token])?.ok_or_else(|| {
        Error::missing("NOT_FOUND", "Ese enlace no corresponde a ningún correo de Traza.")
    })?;
    if now {
        let off = match what {
            What::News => "news = 0, weekly = 0",
            What::Account => "account = 0",
        };
        let sql = format!("UPDATE mail_reader SET {off}, updated_at = ? WHERE stop_token = ?");
        tx.run(&sql, (tx.now(), token))?;
    }
    workspace::name(tx, &tenant)
}

/// Forgets the addresses that nobody confirmed.
pub(crate) fn sweep(tx: &Tx) -> Result<()> {
    tx.run(
        "UPDATE mail_reader SET asked = NULL, asked_hash = NULL, asked_until = NULL
         WHERE asked_until IS NOT NULL
           AND cpdi_utc_deadline(asked_until) <= cpdi_utc_deadline(?)",
        [tx.now()],
    )?;
    Ok(())
}
