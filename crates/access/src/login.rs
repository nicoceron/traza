//! From wanting to enter to an open session. The provider or a mailbox says who someone is.
//! Memberships and invitations, which only live here, say where they may enter.

use http::{HeaderMap, HeaderValue};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use traza_db::{Actor, Pepper, Tx};
use traza_kit::{Error, Kind, Result, canonical, choice, sha256};
use traza_mail::mailer;
use traza_web::{App, Req};
use url::Url;

use crate::{
    billing::Billing,
    connect, invites, letters,
    members::{self, Identity, Member},
    oidc::{self, Provider, Return},
    plan::term,
    session::{self, Door, Jar},
    team,
    workspace::{self, Open},
};

/// Minutes to come back from the provider.
const ATTEMPT: i64 = 10;
/// Minutes to choose or name a workspace once the provider confirmed who someone is.
pub(crate) const CHOOSING: i64 = 30;

/// What someone wants when they press the button.
#[derive(Default)]
pub(crate) struct Start {
    /// Token of an invitation.
    pub invite: Option<String>,
    pub tenant: Option<String>,
    pub signup: bool,
    /// Page to open afterwards, already checked by [`safe_back`].
    pub back: Option<String>,
}

/// The same while they are away. The invitation is kept as its digest.
#[derive(Serialize, Deserialize)]
pub(crate) struct Wish {
    pub invite: Option<String>,
    tenant: Option<String>,
    signup: bool,
    back: Option<String>,
}

impl Start {
    /// Only the hosted service lets people open workspaces.
    pub fn wish(self, app: &App) -> Result<Wish> {
        let mixed = self.invite.is_some() || self.tenant.is_some();
        if self.signup && (mixed || app.find::<Billing>().is_none()) {
            return Err(Error::forbidden(
                "SIGNUP_UNAVAILABLE",
                "Aquí se entra por invitación. Pídela a quien administra tu espacio.",
            ));
        }
        let Self { invite, tenant, signup, back } = self;
        Ok(Wish { invite: invite.map(sha256), tenant, signup, back })
    }
}

/// Someone confirmed who still has to choose or name a workspace.
#[derive(Serialize, Deserialize)]
pub(crate) struct Confirmed {
    pub identity: Identity,
    pub back: Option<String>,
}

pub(crate) enum Arrival {
    /// A new session and the page to open.
    Inside { token: String, back: String },
    /// The same in a workspace that this person has just opened, with days of trial or without.
    Opened { token: String, back: String, trial: bool },
    /// Confirmed, with something left to choose. The secret goes to the browser.
    Choosing(String),
}

choice! {
    /// Why someone is back at the door. The address carries only one of these words, never what
    /// the provider or the person sent.
    pub(crate) enum Motive {
        Again = "reinicio" => "El intento de entrar venció o ya se usó. Empieza de nuevo.",
        Declined = "cancelado" => "No terminaste de entrar. Puedes intentarlo otra vez.",
        Unconfirmed = "identidad" => "No se pudo confirmar quién eres. Intenta de nuevo.",
        Unverified = "correo" => "Tu cuenta tiene un correo sin confirmar. Confírmalo con el proveedor y vuelve.",
        Invite = "invitacion" => "La invitación venció, ya se usó o la retiraron. Pide otra a quien te invitó.",
        OtherEmail = "otro-correo" => "La invitación es para otro correo. Abre de nuevo su enlace y entra con esa cuenta, o pide que inviten a esta.",
        SameEmail = "mismo-correo" => "Ese correo ya está en el equipo con otra cuenta. Escríbelo abajo y entra con el enlace que te mandamos.",
        Mailed = "correo-vencido" => "El enlace venció o ya se usó. Escribe tu correo y te mandamos otro.",
        Link = "enlace" => "El enlace venció o ya se usó. Pide otro a quien administra esta instalación.",
        Unreadable = "ilegible" => "Eso no es un enlace de Traza. Cópialo completo y pégalo otra vez.",
        Away = "proveedor" => "El servicio que confirma quién eres no respondió. Intenta en unos minutos.",
        Failed = "error" => "No se pudo completar la entrada. Intenta de nuevo.",
    }
}

impl Motive {
    pub fn of(error: &Error) -> Self {
        match error.code() {
            "OIDC_FLOW_INVALID" => Self::Again,
            "OIDC_DECLINED" => Self::Declined,
            "OIDC_IDENTITY_INVALID" => Self::Unconfirmed,
            "OIDC_EMAIL_UNVERIFIED" => Self::Unverified,
            "INVITATION_INVALID" => Self::Invite,
            "INVITATION_OTHER_EMAIL" => Self::OtherEmail,
            "INVITATION_SAME_EMAIL" => Self::SameEmail,
            "MAILED_LINK_INVALID" => Self::Mailed,
            "LINK_INVALID" => Self::Link,
            "LINK_UNREADABLE" => Self::Unreadable,
            _ if error.kind() == Kind::Unavailable => Self::Away,
            _ => Self::Failed,
        }
    }
}

/// Whether people enter with an account of their own, which a provider or their mailbox proves.
pub(crate) fn accounts(app: &App) -> bool {
    app.find::<Provider>().is_some() || mailer(app).is_some()
}

/// Refuses what only makes sense where people have their own account.
pub(crate) fn with_accounts(app: &App) -> Result<()> {
    if accounts(app) { Ok(()) } else { provider(app).map(|_| ()) }
}

pub(crate) fn provider(app: &App) -> Result<&Provider> {
    app.find::<Provider>().ok_or_else(|| {
        Error::unavailable(
            "CUSTOMER_LOGIN_DISABLED",
            "Esta instalación no usa cuentas de otro servicio para entrar.",
        )
    })
}

/// Address where the provider sends people back. It is registered there letter by letter.
fn landing(app: &App) -> String {
    app.cfg.link("/v1/auth/callback")
}

/// Starts an attempt: the provider's address and the cookie that ties it to this browser.
pub(crate) async fn start(app: &App, start: Start, trace: &str) -> Result<(Url, HeaderValue)> {
    let provider = provider(app)?;
    let wish = start.wish(app)?;
    let secret = Pepper::token();
    let address = provider.departure(&secret, &landing(app)).await?;
    app.db.write(&Actor::public(trace), |tx| save(tx, &secret, "started", &wish, ATTEMPT))?;
    Ok((address, Jar::SignIn.keep(&app.cfg.origin, &secret, ATTEMPT * 60)))
}

/// Fields that the provider adds to the address when it sends someone back.
#[derive(Debug, Default)]
pub(crate) struct Answer {
    pub code: Option<String>,
    pub state: Option<String>,
    pub issuer: Option<String>,
    pub error: Option<String>,
}

fn expired() -> Error {
    Error::unauthorized("OIDC_FLOW_INVALID", "El intento de entrar venció. Empieza de nuevo.")
}

/// Ends an attempt. It belongs to the browser that started it and works once, so an address
/// copied, sent by someone else or opened twice leads nowhere.
pub(crate) async fn finish(
    app: &App,
    headers: &HeaderMap,
    answer: Answer,
    trace: &str,
) -> Result<Arrival> {
    let provider = provider(app)?;
    let secret = Jar::SignIn.read(&app.cfg.origin, headers).ok_or_else(expired)?;
    if !oidc::same_attempt(&secret, answer.state.as_deref().unwrap_or_default()) {
        return Err(expired());
    }
    let nobody = Actor::public(trace);
    let wish: Wish =
        app.db.write(&nobody, |tx| take(tx, &secret, "started"))?.ok_or_else(expired)?;
    let code = answer.code.filter(|_| answer.error.is_none()).ok_or_else(|| {
        Error::unauthorized("OIDC_DECLINED", "No terminaste de entrar con el proveedor.")
    })?;
    let answer = Return { code: &code, issuer: answer.issuer.as_deref() };
    let identity = provider.confirm(&secret, &landing(app), answer).await?;
    let earlier = Jar::Session.read(&app.cfg.origin, headers);
    app.db.write(&nobody, |tx| settle(tx, identity, wish, earlier.as_deref()))
}

/// Lets in someone whose identity was just confirmed: where they were invited, in the only
/// workspace that they can mean, or in front of a choice.
pub(crate) fn settle(
    tx: &Tx,
    identity: Identity,
    wish: Wish,
    earlier: Option<&str>,
) -> Result<Arrival> {
    let place = match &wish.invite {
        Some(digest) => Some(invites::accept(tx, digest, &identity)?),
        None => place(tx, &identity, &wish)?,
    };
    let Some((principal, tenant)) = place else {
        let secret = Pepper::token();
        save(tx, &secret, "verified", &Confirmed { identity, back: wish.back }, CHOOSING)?;
        return Ok(Arrival::Choosing(secret));
    };
    inside(tx, &identity, (&principal, &tenant), wish.back, earlier)
}

/// The only workspace this person can mean, if there is one.
fn place(tx: &Tx, identity: &Identity, wish: &Wish) -> Result<Option<(String, String)>> {
    if wish.signup {
        return workspace::owned(tx, identity);
    }
    let mut all = members::everywhere(tx, identity)?;
    all.retain(|member| wish.tenant.as_ref().is_none_or(|tenant| *tenant == member.tenant_id));
    Ok(match all.pop() {
        Some(only) if all.is_empty() => Some((only.principal_id, only.tenant_id)),
        _ => None,
    })
}

pub(crate) fn inside(
    tx: &Tx,
    identity: &Identity,
    who: (&str, &str),
    back: Option<String>,
    earlier: Option<&str>,
) -> Result<Arrival> {
    let token = session(tx, identity, who, earlier)?;
    Ok(Arrival::Inside { token, back: back.unwrap_or_else(|| "/".into()) })
}

/// Opens the session and ends the one this browser had.
fn session(
    tx: &Tx,
    identity: &Identity,
    (principal, tenant): (&str, &str),
    earlier: Option<&str>,
) -> Result<String> {
    if let Some(earlier) = earlier {
        session::end(tx, earlier)?;
    }
    let own = tx.as_person(principal, tenant)?;
    let named = tx.exists("SELECT 1 FROM identity_person WHERE principal_id = ?", [principal])?;
    // Someone else may have that name here. Until they choose another one, they go by their email.
    if let Some(name) = identity.name.as_ref().filter(|_| !named)
        && team::clash(&own, name, principal)?.is_none()
    {
        own.rename_person(principal, name)?;
    }
    session::open(&own, Door::Provider)
}

/// Who is choosing a workspace in this browser, and the ones that let them in.
pub(crate) fn choosing(tx: &Tx, secret: &str) -> Result<(Confirmed, Vec<Member>)> {
    let sql = "SELECT body_json FROM identity_sign_in WHERE flow_hash = ? AND stage = 'verified'
                 AND cpdi_utc_deadline(expires_at) > cpdi_utc_deadline(?)";
    let confirmed: Confirmed = tx.doc(sql, (key(secret), tx.now()))?.ok_or_else(expired)?;
    let places = members::everywhere(tx, &confirmed.identity)?;
    Ok((confirmed, places))
}

/// Enters one of the workspaces of the person who is choosing.
pub(crate) fn choose(
    tx: &Tx,
    secret: &str,
    tenant: &str,
    earlier: Option<&str>,
) -> Result<Arrival> {
    let confirmed: Confirmed = take(tx, secret, "verified")?.ok_or_else(expired)?;
    enter(tx, &confirmed.identity, tenant, confirmed.back.clone(), earlier)
}

/// The place of an identity in a workspace.
pub(crate) fn place_in(tx: &Tx, identity: &Identity, tenant: &str) -> Result<Member> {
    let mut places = members::everywhere(tx, identity)?.into_iter();
    places.find(|member| member.tenant_id == tenant).ok_or_else(|| {
        Error::forbidden("MEMBERSHIP_REQUIRED", "Tu cuenta no tiene acceso a ese espacio.")
    })
}

/// Enters `tenant` when it is one of the workspaces of an identity.
fn enter(
    tx: &Tx,
    identity: &Identity,
    tenant: &str,
    back: Option<String>,
    earlier: Option<&str>,
) -> Result<Arrival> {
    let place = place_in(tx, identity, tenant)?;
    inside(tx, identity, (&place.principal_id, &place.tenant_id), back, earlier)
}

/// The other workspaces that let the current person in, with their names.
pub(crate) fn other_places(tx: &Tx) -> Result<Vec<(Member, String)>> {
    let Some(identity) = Identity::of(tx, tx.principal_id()?)? else { return Ok(Vec::new()) };
    let here = tx.tenant()?;
    let places = members::everywhere(tx, &identity)?;
    let mut named = Vec::new();
    for place in places.into_iter().filter(|place| place.tenant_id != here) {
        let name = workspace::name(tx, &place.tenant_id)?;
        named.push((place, name));
    }
    Ok(named)
}

/// Who the current person is, when they signed in with their own account. A one-time link proves
/// less than that: it opens one workspace and no other.
pub(crate) fn proven(tx: &Tx, token: Option<&str>) -> Result<Option<Identity>> {
    let session = token.map(|token| session::find(tx, token)).transpose()?.flatten();
    let proven = session.is_some_and(|session| session.door == Door::Provider);
    if proven { Identity::of(tx, tx.principal_id()?) } else { Ok(None) }
}

/// Moves someone to another of their workspaces, in a new session.
pub(crate) fn switch(tx: &Tx, token: Option<&str>, tenant: &str) -> Result<Arrival> {
    let identity = proven(tx, token)?.ok_or_else(elsewhere)?;
    enter(tx, &identity, tenant, None, token)
}

/// Whoever came in with a one-time link does not reach their other workspaces.
pub(crate) fn elsewhere() -> Error {
    Error::unauthorized("SESSION_INVALID", "Entra con tu cuenta para pasar a otro espacio.")
}

/// Opens a workspace for the person who is choosing and enters it.
pub(crate) fn open(
    tx: &Tx,
    pepper: &Pepper,
    secret: &str,
    form: &Open,
    earlier: Option<&str>,
) -> Result<Arrival> {
    let Confirmed { identity, back } = take(tx, secret, "verified")?.ok_or_else(expired)?;
    let (principal, tenant) = workspace::open(tx, pepper, &identity, form)?;
    let trial = term::best(tx, &tenant)?.is_some();
    let token = session(tx, &identity, (&principal, &tenant), earlier)?;
    Ok(Arrival::Opened { token, back: back.unwrap_or_else(|| "/".into()), trial })
}

fn key(secret: &str) -> String {
    sha256(format!("sign-in:{secret}"))
}

fn save(tx: &Tx, secret: &str, stage: &str, body: &impl Serialize, minutes: i64) -> Result<()> {
    let expires = tx.now() + chrono::TimeDelta::minutes(minutes);
    tx.run(
        "INSERT INTO identity_sign_in (flow_hash, stage, body_json, created_at, expires_at)
         VALUES (?, ?, ?, ?, ?)",
        (key(secret), stage, canonical(body), tx.now(), expires),
    )?;
    Ok(())
}

/// Reads an attempt and deletes it, so it cannot be used again.
fn take<T: DeserializeOwned>(tx: &Tx, secret: &str, stage: &str) -> Result<Option<T>> {
    tx.doc(
        "DELETE FROM identity_sign_in WHERE flow_hash = ? AND stage = ?
           AND cpdi_utc_deadline(expires_at) > cpdi_utc_deadline(?) RETURNING body_json",
        (key(secret), stage, tx.now()),
    )
}

/// Deletes the attempts nobody finished.
pub(crate) fn sweep(tx: &Tx) -> Result<()> {
    for table in ["identity_sign_in", "identity_mailed_link"] {
        tx.run(
            &format!(
                "DELETE FROM {table}
                 WHERE cpdi_utc_deadline(expires_at) <= cpdi_utc_deadline(?)"
            ),
            [tx.now()],
        )?;
    }
    letters::sweep(tx)?;
    connect::sweep(tx)
}

/// A page of this installation to open after signing in. Whatever could lead to another site,
/// or back to the door, is dropped.
pub fn safe_back(origin: &Url, text: &str) -> Option<String> {
    let odd = |c: char| c.is_control() || c.is_whitespace() || c == '\\';
    if !text.starts_with('/') || text.len() > 2000 || text.contains(odd) {
        return None;
    }
    let url = origin.join(text).ok().filter(|url| url.origin() == origin.origin())?;
    let path = url.path();
    let door = matches!(path, "/entrar" | "/salir" | "/empezar") || Req::is_api(path);
    // The parser resolves dots, and what is left could still read as the name of another site.
    if door || path.starts_with("//") {
        return None;
    }
    Some(match url.query() {
        Some(query) => format!("{path}?{query}"),
        None => path.to_owned(),
    })
}
