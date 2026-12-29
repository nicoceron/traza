//! Who belongs to a workspace and what each person may do in it.

use std::{collections::HashSet, fmt};

use serde::{Deserialize, Deserializer, Serialize, de::Error as _};
use traza_db::{Row, Tx, permissions_for, rusqlite};
use traza_kit::{At, Check, Error, Result, Rule, canonical, choice, rule};

use crate::{
    connect, invites, link,
    local::OWNER,
    plan::{self, Measure},
    session,
};

choice! {
    /// What a person may do in a workspace.
    pub enum Role {
        Viewer = "viewer" => "Lectura",
        Analyst = "analyst" => "Análisis",
        Reviewer = "reviewer" => "Revisión",
        Admin = "workspace_admin" => "Administración",
    }
}

impl Role {
    pub const fn explain(self) -> &'static str {
        match self {
            Self::Viewer => "Ve los casos, los informes y las fuentes, sin cambiar nada.",
            Self::Analyst => "Crea casos, investiga, verifica empresas y prepara informes.",
            Self::Reviewer => "Revisa el trabajo de otras personas y lo aprueba o lo devuelve.",
            Self::Admin => {
                "Hace todo lo de Análisis y además invita personas, crea claves y define \
                 políticas y listas. No aprueba casos."
            }
        }
    }
}

/// An address as people type it, kept in lowercase so that it compares equal.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(transparent)]
pub struct Email(String);

impl Email {
    pub fn new(value: &str) -> std::result::Result<Self, &'static str> {
        let value = value.trim().to_lowercase();
        let whole = (3..=254).contains(&value.chars().count())
            && !value.chars().any(|c| c.is_whitespace() || c.is_control());
        let parts = value.split_once('@').filter(|(name, domain)| {
            !name.is_empty()
                && !domain.contains('@')
                && domain.contains('.')
                && domain.split('.').all(|label| !label.is_empty())
        });
        if whole && parts.is_some() { Ok(Self(value)) } else { Err("EMAIL_INVALID") }
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }
}

impl fmt::Display for Email {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl<'de> Deserialize<'de> for Email {
    fn deserialize<D: Deserializer<'de>>(source: D) -> std::result::Result<Self, D::Error> {
        Self::new(&String::deserialize(source)?).map_err(D::Error::custom)
    }
}

/// Someone whose identity the sign-in provider confirmed.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub(crate) struct Identity {
    pub issuer: String,
    pub subject: String,
    pub email: String,
    pub name: Option<String>,
    /// Whoever confirmed the identity also answers for the mailbox. Then it opens every
    /// workspace that knows that address, whatever account it was with.
    #[serde(default)]
    pub mailbox: bool,
}

impl Identity {
    /// Someone who opened a link that was only sent to their mailbox.
    pub fn mailed(email: &str, name: Option<String>) -> Self {
        let email = email.to_owned();
        Self { issuer: MAILBOX.into(), subject: email.clone(), email, name, mailbox: true }
    }

    /// Who a member is for whoever confirmed it when they joined.
    pub fn of(tx: &Tx, principal: &str) -> Result<Option<Self>> {
        tx.one(
            "SELECT issuer, subject, email FROM identity_membership WHERE principal_id = ?",
            [principal],
            |row| {
                let (issuer, subject): (String, _) = (row.get(0)?, row.get(1)?);
                let mailbox = issuer == MAILBOX;
                Ok(Self { issuer, subject, email: row.get(2)?, name: None, mailbox })
            },
        )
    }

    /// The address that opens workspaces by itself, when it is proven.
    fn proven(&self) -> Option<&str> {
        self.mailbox.then_some(&self.email)
    }

    /// The three values that [`THEIRS`] needs.
    pub fn key(&self) -> (&str, &str, Option<&str>) {
        (&self.issuer, &self.subject, self.proven())
    }
}

/// How the identities that a mailbox proves name who confirmed them.
const MAILBOX: &str = "email";

/// Whether the membership `m` is of an identity, given its [`Identity::key`] as the first three
/// parameters.
pub(crate) const THEIRS: &str = "(m.issuer = ?1 AND m.subject = ?2 OR m.email = ?3)";

#[derive(Debug, Clone, Serialize)]
pub struct Member {
    pub principal_id: String,
    pub tenant_id: String,
    pub email: String,
    pub role: Role,
    pub active: bool,
    /// Goes up with every change, so that two people do not overwrite each other.
    pub version: i64,
    pub joined_at: At,
}

impl Member {
    fn read(row: &Row<'_>) -> rusqlite::Result<Self> {
        Ok(Self {
            principal_id: row.get(0)?,
            tenant_id: row.get(1)?,
            email: row.get(2)?,
            role: row.get(3)?,
            active: row.get(4)?,
            version: row.get(5)?,
            joined_at: row.get(6)?,
        })
    }
}

const MEMBER: &str = "SELECT m.principal_id, m.tenant_id, m.email, m.role, p.active, m.version,
        m.joined_at
     FROM identity_membership m JOIN identity_principal p ON p.principal_id = m.principal_id";

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct UpdateMember {
    pub role: Role,
    pub active: bool,
    pub expected_version: i64,
}

impl Check for UpdateMember {
    fn check(&self) -> std::result::Result<(), Rule> {
        rule!(self.expected_version >= 1, "VERSION_INVALID", "expected_version");
        Ok(())
    }
}

pub fn list(tx: &Tx, limit: usize, offset: usize) -> Result<Vec<Member>> {
    tx.require("membership:manage")?;
    tx.all(
        &format!(
            "{MEMBER} WHERE m.tenant_id = ? ORDER BY m.joined_at, m.principal_id LIMIT ? OFFSET ?"
        ),
        (tx.tenant()?, limit as i64, offset as i64),
        Member::read,
    )
}

pub(crate) fn find(tx: &Tx, tenant: &str, principal: &str) -> Result<Option<Member>> {
    let sql = format!("{MEMBER} WHERE m.tenant_id = ? AND m.principal_id = ?");
    tx.one(&sql, (tenant, principal), Member::read)
}

/// The membership of a confirmed identity in one workspace, active or not.
pub(crate) fn of(tx: &Tx, tenant: &str, identity: &Identity) -> Result<Option<Member>> {
    let (issuer, subject, email) = identity.key();
    let sql = format!(
        "{MEMBER} WHERE {THEIRS} AND m.tenant_id = ?4 ORDER BY m.subject = ?2 DESC, m.joined_at"
    );
    tx.one(&sql, (issuer, subject, email, tenant), Member::read)
}

/// Whether somebody in a workspace already goes by an address.
pub(crate) fn known(tx: &Tx, tenant: &str, email: &str) -> Result<bool> {
    let sql = "SELECT 1 FROM identity_membership WHERE tenant_id = ? AND email = ?";
    tx.exists(sql, (tenant, email))
}

/// Every workspace that lets this identity in today, by name.
pub(crate) fn everywhere(tx: &Tx, identity: &Identity) -> Result<Vec<Member>> {
    let sql = format!(
        "{MEMBER} JOIN identity_tenant t ON t.tenant_id = m.tenant_id
         WHERE {THEIRS} AND p.active = 1 AND t.status = 'active'
         ORDER BY m.subject = ?2 DESC, m.joined_at, m.principal_id LIMIT 100"
    );
    let mut places = tx.all(&sql, identity.key(), Member::read)?;
    // One person can be twice in the same workspace, with an account and with their mailbox.
    let mut seen = HashSet::new();
    places.retain(|place| seen.insert(place.tenant_id.clone()));
    places.sort_by_key(|place| place.joined_at);
    Ok(places)
}

/// Adds a confirmed identity to a workspace for the first time.
pub(crate) fn add(
    tx: &Tx,
    identity: &Identity,
    principal: &str,
    tenant: &str,
    role: Role,
) -> Result<()> {
    tx.run(
        "INSERT INTO identity_principal
         (principal_id, principal_type, tenant_id, roles_json, permissions_json, active, created_at)
         VALUES (?, 'user', ?, ?, ?, 1, ?)",
        (
            principal,
            tenant,
            canonical(&[role]),
            canonical(&permissions_for(&[role.as_str()])?),
            tx.now(),
        ),
    )?;
    tx.run(
        "INSERT INTO identity_membership
         (principal_id, tenant_id, issuer, subject, email, role, version, joined_at)
         VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
        (
            principal,
            tenant,
            &identity.issuer,
            &identity.subject,
            identity.email.to_lowercase(),
            role,
            tx.now(),
        ),
    )?;
    Ok(())
}

pub fn update(tx: &Tx, principal: &str, body: &UpdateMember) -> Result<Member> {
    tx.require("membership:manage")?;
    let member = find(tx, tx.tenant()?, principal)?.ok_or_else(missing)?;
    if member.version != body.expected_version {
        return Err(changed());
    }
    let steps_down =
        member.role == Role::Admin && member.active && (body.role != Role::Admin || !body.active);
    if steps_down {
        keeps_owner(tx, principal)?;
        keeps_admin(tx, principal)?;
    }
    if body.active && !member.active {
        plan::admit(tx, Measure::People, 1)?;
    }
    set(tx, &member, body.role, body.active)
}

/// Writes what a member may do and signs them out everywhere, so nothing opened with the old
/// role survives.
pub(crate) fn set(tx: &Tx, member: &Member, role: Role, active: bool) -> Result<Member> {
    let (id, tenant) = (&member.principal_id, &member.tenant_id);
    allow(tx, tenant, id, &[role.to_string()], active)?;
    tx.run_one(
        "UPDATE identity_membership SET role = ?, version = version + 1
         WHERE principal_id = ? AND version = ?",
        (role, id, member.version),
        changed,
    )?;
    tx.audit(
        session::event("identity_membership_changed", id)
            .meta("role", role)
            .meta("active", active)
            .meta("version", member.version + 1),
    )?;
    Ok(Member { role, active, version: member.version + 1, ..member.clone() })
}

/// The part of a change that members and people of this computer share. Whoever stops managing
/// people also loses the ways in they had handed out, because one sent to themselves would let
/// them back in.
pub(crate) fn allow(tx: &Tx, tenant: &str, id: &str, roles: &[String], active: bool) -> Result<()> {
    let permissions = permissions_for(roles)?;
    tx.run_one(
        "UPDATE identity_principal SET roles_json = ?, permissions_json = ?, active = ?
         WHERE principal_id = ? AND tenant_id = ?",
        (canonical(&roles), canonical(&permissions), active, id, tenant),
        missing,
    )?;
    session::end_all(tx, id)?;
    link::withdraw(tx, id)?;
    // Programs do what the person can at each moment, so a new role does not disconnect them.
    if !active {
        connect::end_all(tx, id)?;
    }
    let manages = permissions.iter().any(|one| matches!(one.as_str(), "*" | "membership:manage"));
    if active && manages {
        return Ok(());
    }
    link::withdraw_made_by(tx, id)?;
    invites::withdraw_sent_by(tx, id)
}

/// Whoever pays keeps the control of the workspace.
fn keeps_owner(tx: &Tx, principal: &str) -> Result<()> {
    if tx.exists("SELECT 1 FROM billing_workspace WHERE owner_id = ?", [principal])? {
        return Err(Error::conflict(
            "BILLING_OWNER_REQUIRED",
            "Quien paga la suscripción debe seguir administrando el espacio.",
        ));
    }
    Ok(())
}

/// Someone else must manage the workspace. In the one of the installation its owner always does.
fn keeps_admin(tx: &Tx, principal: &str) -> Result<()> {
    let other = tx.exists(
        "SELECT 1 FROM identity_principal p
         LEFT JOIN identity_membership m ON m.principal_id = p.principal_id
         WHERE p.tenant_id = ? AND p.principal_id <> ? AND p.active = 1
           AND (m.role = 'workspace_admin' OR p.principal_id = ?)",
        (tx.tenant()?, principal, OWNER),
    )?;
    if other {
        return Ok(());
    }
    Err(Error::conflict(
        "LAST_WORKSPACE_ADMIN",
        "Es la última persona que administra el espacio. Dale antes ese rol a otra.",
    ))
}

pub(crate) fn missing() -> Error {
    Error::missing("NOT_FOUND", "Esa persona no está en este espacio.")
}

pub(crate) fn changed() -> Error {
    Error::conflict(
        "MEMBERSHIP_CONFLICT",
        "El acceso de esta persona cambió mientras lo veías. Recarga la página y revísalo.",
    )
}
