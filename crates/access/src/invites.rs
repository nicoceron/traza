//! Invitations. Each one is for one email, works once and ends on its own.

use chrono::TimeDelta;
use serde::{Deserialize, Serialize};
use subtle::ConstantTimeEq;
use traza_db::{Pepper, Row, Tx, rusqlite};
use traza_kit::{At, Check, Error, Result, Rule, rule, sha256, time};
use traza_mail::{Kind, Letter, Order, mailer};
use traza_web::App;

use crate::{
    letters,
    members::{self, Email, Identity, Role},
    plan::{self, Measure},
    session::event,
    workspace,
};

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct InviteMember {
    pub email: Email,
    #[serde(default = "least")]
    pub role: Role,
    #[serde(default = "three_days")]
    pub expires_in_hours: i64,
}

const fn least() -> Role {
    Role::Viewer
}

const fn three_days() -> i64 {
    72
}

impl Check for InviteMember {
    fn check(&self) -> std::result::Result<(), Rule> {
        rule!(
            (1..=168).contains(&self.expires_in_hours),
            "INVITATION_EXPIRY_INVALID",
            "expires_in_hours"
        );
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct Invite {
    pub invite_id: String,
    pub tenant_id: String,
    pub email: String,
    pub role: Role,
    pub created_by: String,
    pub created_at: At,
    pub expires_at: At,
    pub accepted_at: Option<At>,
    pub revoked_at: Option<At>,
    /// Its link only travelled by email.
    #[serde(skip)]
    pub mailed: bool,
}

impl Invite {
    fn read(row: &Row<'_>) -> rusqlite::Result<Self> {
        Ok(Self {
            invite_id: row.get(0)?,
            tenant_id: row.get(1)?,
            email: row.get(2)?,
            role: row.get(3)?,
            created_by: row.get(4)?,
            created_at: row.get(5)?,
            expires_at: row.get(6)?,
            accepted_at: row.get(7)?,
            revoked_at: row.get(8)?,
            mailed: row.get(9)?,
        })
    }

    pub fn pending(&self, now: At) -> bool {
        self.accepted_at.is_none() && self.revoked_at.is_none() && self.expires_at > now
    }
}

const INVITE: &str = "SELECT i.invite_id, i.tenant_id, i.email, i.role, i.created_by, i.created_at,
        i.expires_at, i.accepted_at, i.revoked_at, i.mailed, i.principal_id
     FROM identity_invite i";

/// A new invitation. The token exists only in this answer.
#[derive(Serialize)]
pub struct Invited {
    pub invite: Invite,
    pub token: String,
}

pub fn list(tx: &Tx, limit: usize, offset: usize) -> Result<Vec<Invite>> {
    tx.require("membership:manage")?;
    tx.all(
        &format!(
            "{INVITE} WHERE i.tenant_id = ? ORDER BY i.created_at DESC, i.invite_id
             LIMIT ? OFFSET ?"
        ),
        (tx.tenant()?, limit as i64, offset as i64),
        Invite::read,
    )
}

/// Invitations nobody has used, retired or let expire.
pub(crate) fn pending(tx: &Tx) -> Result<Vec<Invite>> {
    tx.require("membership:manage")?;
    let sql = format!(
        "{INVITE} WHERE i.tenant_id = ? AND i.accepted_at IS NULL AND i.revoked_at IS NULL
           AND cpdi_utc_deadline(i.expires_at) > cpdi_utc_deadline(?)
         ORDER BY i.created_at DESC, i.invite_id LIMIT 200"
    );
    tx.all(&sql, (tx.tenant()?, tx.now()), Invite::read)
}

pub fn create(tx: &Tx, body: &InviteMember) -> Result<Invited> {
    tx.require("membership:manage")?;
    write(tx, tx.tenant()?, body)
}

/// Writes an invitation to `tenant`, which may be one that its operator is preparing.
pub(crate) fn write(tx: &Tx, tenant: &str, body: &InviteMember) -> Result<Invited> {
    let waiting = format!("{INVITE} WHERE i.tenant_id = ? AND i.email = ?");
    let earlier = tx.all(&waiting, (tenant, body.email.as_str()), Invite::read)?;
    if earlier.iter().any(|invite| invite.pending(tx.now())) {
        return Err(Error::conflict(
            "INVITATION_ALREADY_PENDING",
            "Ese correo ya tiene una invitación pendiente. Reemplaza su enlace o retírala.",
        )
        .on("email"));
    }
    plan::admit_in(tx, tenant, Measure::People, 1).map_err(|error| error.on("email"))?;
    let token = Pepper::token();
    let id = tx.id("invite");
    tx.run(
        "INSERT INTO identity_invite
         (invite_id, tenant_id, principal_id, email, role, token_hash, created_by, created_at,
          expires_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            &id,
            tenant,
            tx.id("member"),
            body.email.as_str(),
            body.role,
            sha256(&token),
            tx.principal_id()?,
            tx.now(),
            tx.now() + TimeDelta::hours(body.expires_in_hours),
        ),
    )?;
    tx.audit(
        event("identity_invite_created", &id)
            .meta("invited_tenant", tenant)
            .meta("role", body.role),
    )?;
    Ok(Invited { invite: get(tx, tenant, &id)?, token })
}

/// Letters with invitations that a workspace can send in a day.
const DAILY: i64 = 40;

/// Sends an invitation by email where there is a mail service. Nobody else sees its link then,
/// so whoever opens it proves that the mailbox is theirs.
pub(crate) fn mail(tx: &Tx, app: &App, mut invited: Invited) -> Result<Invited> {
    let Some(mailer) = mailer(app) else { return Ok(invited) };
    let invite = &invited.invite;
    let tenant = invite.tenant_id.as_str();
    if traza_mail::written(tx, tenant, Kind::Invite, tx.now() - TimeDelta::days(1))? >= DAILY {
        return Err(Error::rate_limited(
            "INVITATIONS_DAILY_LIMIT",
            "Este espacio ya mandó muchas invitaciones hoy. Crea un enlace, o intenta mañana.",
        )
        .on("email"));
    }
    tx.run("UPDATE identity_invite SET mailed = 1 WHERE invite_id = ?", [&invite.invite_id])?;
    let by = letters::tame(&tx.name_of(&invite.created_by)?, "Alguien de tu equipo");
    let workspace = letters::tame(&workspace::name(tx, tenant)?, "su espacio");
    let letter = Letter::new(format!("{by} te invitó a {workspace} en Traza"))
        .text(format!(
            "Vas a trabajar en {workspace} con el rol {}. {}",
            invite.role.label(),
            invite.role.explain()
        ))
        .button(
            "Aceptar la invitación",
            app.cfg.link(&format!("/entrar?invitacion={}", invited.token)),
        )
        .text(format!(
            "El enlace es solo para ti y vence el {}. Traza reúne lo que el Estado publica sobre cada entidad, contrato y municipio.",
            time::moment(invite.expires_at)
        ))
        .because(format!(
            "Te escribimos porque {by} puso tu correo en Traza. Si no conoces a esa persona, no tienes que hacer nada."
        ));
    let order = Order {
        kind: Kind::Invite,
        to: &invite.email,
        about: invite.invite_id.clone(),
        until: invite.expires_at,
        tenant: Some(tenant),
    };
    mailer.queue(tx, &order, &letter)?;
    invited.invite.mailed = true;
    Ok(invited)
}

fn get(tx: &Tx, tenant: &str, id: &str) -> Result<Invite> {
    let sql = format!("{INVITE} WHERE i.tenant_id = ? AND i.invite_id = ?");
    tx.one(&sql, (tenant, id), Invite::read)?
        .ok_or_else(|| Error::missing("NOT_FOUND", "Esa invitación no existe en este espacio."))
}

pub fn revoke(tx: &Tx, id: &str) -> Result<Invite> {
    tx.require("membership:manage")?;
    let invite = get(tx, tx.tenant()?, id)?;
    if invite.accepted_at.is_some() {
        return Err(Error::conflict(
            "CONFLICT",
            "Esa invitación ya se usó. Quita el acceso de la persona en la lista del equipo.",
        ));
    }
    if invite.revoked_at.is_none() {
        withdraw(tx, id)?;
        tx.audit(event("identity_invite_revoked", id))?;
    }
    get(tx, &invite.tenant_id, id)
}

pub(crate) fn withdraw(tx: &Tx, id: &str) -> Result<()> {
    tx.run("UPDATE identity_invite SET revoked_at = ? WHERE invite_id = ?", (tx.now(), id))?;
    Ok(())
}

/// Retires the invitations that someone sent and nobody has used.
pub(crate) fn withdraw_sent_by(tx: &Tx, person: &str) -> Result<()> {
    let waiting: Vec<String> = tx.values(
        "SELECT invite_id FROM identity_invite
         WHERE created_by = ? AND accepted_at IS NULL AND revoked_at IS NULL
           AND cpdi_utc_deadline(expires_at) > cpdi_utc_deadline(?)",
        (person, tx.now()),
    )?;
    for id in &waiting {
        withdraw(tx, id)?;
        tx.audit(event("identity_invite_revoked", id))?;
    }
    Ok(())
}

/// Retires a pending invitation and writes the same one with a new link and a new term.
pub(crate) fn replace(tx: &Tx, id: &str) -> Result<Invited> {
    let old = revoke(tx, id)?;
    let hours = (old.expires_at - old.created_at).num_hours().clamp(1, 168);
    let email = Email::new(&old.email).map_err(|code| Error::validation(None, code))?;
    create(tx, &InviteMember { email, role: old.role, expires_in_hours: hours })
}

/// What someone who received an invitation needs to know before accepting it.
pub(crate) struct Preview {
    pub workspace: String,
    pub by: String,
    pub invite: Invite,
}

/// Reads an invitation for whoever holds its link.
pub(crate) fn preview(tx: &Tx, token: &str) -> Result<Preview> {
    let (invite, _) = by_digest(tx, &sha256(token))?;
    Ok(Preview {
        workspace: workspace::name(tx, &invite.tenant_id)?,
        by: tx.name_of(&invite.created_by)?,
        invite,
    })
}

pub(crate) fn invalid() -> Error {
    Error::unauthorized(
        "INVITATION_INVALID",
        "La invitación venció, ya se usó o la retiraron. Pide otra a quien te invitó.",
    )
}

/// Accepts an invitation with nothing more than its link, which is enough when it only travelled
/// by email. Answers who it lets in.
pub(crate) fn accept_mailed(
    tx: &Tx,
    token: &str,
    name: &str,
) -> Result<(Identity, String, String)> {
    let digest = sha256(token);
    let (invite, _) = by_digest(tx, &digest)?;
    if !invite.mailed {
        return Err(Error::forbidden(
            "INVITATION_UNPROVEN",
            "Para usar esta invitación, confirma primero que el correo es tuyo.",
        ));
    }
    let identity = Identity::mailed(&invite.email, Some(name.to_owned()));
    let (principal, tenant) = accept(tx, &digest, &identity)?;
    Ok((identity, principal, tenant))
}

/// A usable invitation and the identifier its person will have.
fn by_digest(tx: &Tx, digest: &str) -> Result<(Invite, String)> {
    let sql = format!(
        "{INVITE} JOIN identity_tenant t ON t.tenant_id = i.tenant_id
         WHERE i.token_hash = ? AND t.status = 'active'"
    );
    tx.one(&sql, [digest], |row| Ok((Invite::read(row)?, row.get(10)?)))?
        .filter(|(invite, _)| invite.pending(tx.now()))
        .ok_or_else(invalid)
}

/// Lets a confirmed identity into the workspace it was invited to, and says who it is there.
///
/// Someone who already belongs simply enters. Someone whose access had ended recovers it under
/// the same identity, so their earlier work keeps their name.
pub(crate) fn accept(tx: &Tx, digest: &str, identity: &Identity) -> Result<(String, String)> {
    let (invite, principal) = by_digest(tx, digest)?;
    let email = identity.email.to_lowercase();
    if !bool::from(invite.email.as_bytes().ct_eq(email.as_bytes())) {
        return Err(Error::unauthorized(
            "INVITATION_OTHER_EMAIL",
            "La invitación es para otro correo. Entra con esa cuenta o pide que inviten a esta.",
        ));
    }
    let tenant = invite.tenant_id;
    // Whoever comes was already counted when they were invited, but the plan may be smaller now.
    plan::admit_in(tx, &tenant, Measure::People, 0).map_err(|_| {
        Error::forbidden(
            "INVITATION_WITHOUT_ROOM",
            "El plan de ese espacio ya no alcanza para más personas. Avísale a quien te invitó.",
        )
    })?;
    let principal = match members::of(tx, &tenant, identity)? {
        Some(member) if member.active => member.principal_id,
        Some(member) => {
            members::set(&tx.as_system(&tenant)?, &member, invite.role, true)?;
            member.principal_id
        }
        None if members::known(tx, &tenant, &email)? => {
            return Err(Error::unauthorized(
                "INVITATION_SAME_EMAIL",
                "Ese correo ya está en el equipo con otra cuenta. Entra con un enlace a tu correo.",
            ));
        }
        None => {
            members::add(tx, identity, &principal, &tenant, invite.role)?;
            principal
        }
    };
    tx.run_one(
        "UPDATE identity_invite SET accepted_at = ?
         WHERE invite_id = ? AND accepted_at IS NULL AND revoked_at IS NULL",
        (tx.now(), &invite.invite_id),
        invalid,
    )?;
    tx.as_person(&principal, &tenant)?
        .audit(event("identity_invite_accepted", &invite.invite_id).meta("role", invite.role))?;
    Ok((principal, tenant))
}
