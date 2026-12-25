//! Workspaces: their name, and how a new one starts, either by the person who will own it or by
//! an operator who prepares it for an organization.

use serde::Deserialize;
use traza_db::{Pepper, Tx};
use traza_kit::{Check, Error, Result, Rule, Str, rule, sha256, unchecked};

use crate::{
    invites::{self, InviteMember, Invited},
    local::TENANT,
    members::{self, Identity, Role, THEIRS},
    plan::term,
    session::event,
    team,
};

/// Version of the terms that someone accepts when they open a workspace.
pub(crate) const TERMS: &str = "2026-12-25";

/// The name people gave a workspace.
pub(crate) fn given(tx: &Tx, tenant: &str) -> Result<Option<String>> {
    tx.value("SELECT display_name FROM identity_workspace WHERE tenant_id = ?", [tenant])
}

/// The same, or one that reads well when nobody has named it.
pub fn name(tx: &Tx, tenant: &str) -> Result<String> {
    Ok(given(tx, tenant)?.unwrap_or_else(|| {
        let internal = tenant == TENANT || tenant.starts_with("traza-");
        if internal { "Espacio de trabajo".into() } else { tenant.to_owned() }
    }))
}

pub(crate) fn rename(tx: &Tx, name: &Str<1, 120>) -> Result<()> {
    tx.require("membership:manage")?;
    let tenant = tx.tenant()?;
    write_name(tx, tenant, name)?;
    tx.audit(event("workspace_renamed", tenant).meta("name", name))?;
    Ok(())
}

fn write_name(tx: &Tx, tenant: &str, name: &str) -> Result<()> {
    tx.run(
        "INSERT INTO identity_workspace VALUES (?1, ?2, ?3)
         ON CONFLICT(tenant_id) DO UPDATE SET display_name = ?2, updated_at = ?3",
        (tenant, name, tx.now()),
    )?;
    Ok(())
}

/// Lets the people of a closed workspace enter again, when one of them asks whoever operates
/// the service. What was withdrawn when it closed stays withdrawn.
pub(crate) fn reopen(tx: &Tx, tenant: &str) -> Result<()> {
    tx.require("organization:create")?;
    let own = tx.as_system(tenant)?;
    let opened = own.run(
        "UPDATE identity_tenant SET status = 'active' WHERE tenant_id = ?1 AND status = 'offboarded'
         AND NOT EXISTS (SELECT 1 FROM leaving WHERE tenant_id = ?1 AND closed_at IS NOT NULL)",
        [tenant],
    )?;
    if opened == 0 {
        return Err(Error::conflict("WORKSPACE_NOT_CLOSED", "El espacio no está cerrado."));
    }
    own.audit(event("workspace_reopened", tenant).meta("reopened_by", tx.principal_id()?))?;
    Ok(())
}

/// The first page of someone who arrives without a workspace.
#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Open {
    pub workspace: Str<1, 120>,
    pub name: Str<1, 120>,
    #[serde(default)]
    pub terms: bool,
}

impl Check for Open {
    fn check(&self) -> std::result::Result<(), Rule> {
        rule!(self.terms, "TERMS_REQUIRED", "terms");
        Ok(())
    }
}

/// The workspace this identity opened and pays for. Each one can open only one.
pub(crate) fn owned(tx: &Tx, identity: &Identity) -> Result<Option<(String, String)>> {
    let sql = format!(
        "SELECT m.principal_id, m.tenant_id FROM identity_membership m
         JOIN billing_workspace b ON b.owner_id = m.principal_id
         JOIN identity_principal p ON p.principal_id = m.principal_id AND p.active = 1
         JOIN identity_tenant t ON t.tenant_id = m.tenant_id AND t.status = 'active'
         WHERE {THEIRS} ORDER BY m.joined_at"
    );
    tx.one(&sql, identity.key(), |row| Ok((row.get(0)?, row.get(1)?)))
}

/// Opens a workspace for a confirmed identity, who becomes its administrator and its payer.
pub(crate) fn open(
    tx: &Tx,
    pepper: &Pepper,
    identity: &Identity,
    form: &Open,
) -> Result<(String, String)> {
    if owned(tx, identity)?.is_some() {
        return Err(Error::conflict("CONFLICT", "Ya abriste un espacio con esta cuenta."));
    }
    let (principal, tenant) = (tx.id("member"), format!("traza-{}", random(20)));
    tx.run(
        "INSERT INTO identity_tenant(tenant_id, status, created_at) VALUES (?, 'active', ?)",
        (&tenant, tx.now()),
    )?;
    members::add(tx, identity, &principal, &tenant, Role::Admin)?;
    write_name(tx, &tenant, &form.workspace)?;
    tx.run(
        "INSERT INTO billing_workspace (tenant_id, owner_id, external_id, created_at)
         VALUES (?, ?, ?, ?)",
        (&tenant, &principal, format!("traza_{}", random(32)), tx.now()),
    )?;
    if term::untried(tx, pepper, identity)? {
        term::begin_trial(tx, pepper, &tenant, identity)?;
    }
    let own = tx.as_person(&principal, &tenant)?;
    team::free(&own, &form.name, &principal)?;
    own.rename_person(&principal, &form.name)?;
    own.audit(
        event("workspace_registered", &tenant).meta("terms", TERMS).meta("name", &form.workspace),
    )?;
    Ok((principal, tenant))
}

/// Random hexadecimal text of `length` characters, up to 64.
fn random(length: usize) -> String {
    sha256(Pepper::token())[..length].to_owned()
}

/// An organization that an operator prepares for its first administrator.
#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Onboard {
    pub tenant_id: String,
    pub administrator: InviteMember,
    /// Replaces the first invitation when nobody has used it.
    #[serde(default)]
    pub replace_pending: bool,
}

impl Check for Onboard {
    fn check(&self) -> std::result::Result<(), Rule> {
        let id = &self.tenant_id;
        let shape = (3..=63).contains(&id.len())
            && id.starts_with(|c: char| c.is_ascii_lowercase())
            && id.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-');
        rule!(shape, "ORGANIZATION_ID_INVALID", "tenant_id");
        self.administrator.check()
    }
}

pub fn onboard(tx: &Tx, body: &Onboard) -> Result<Invited> {
    tx.require("organization:create")?;
    if body.administrator.role != Role::Admin {
        return Err(Error::conflict(
            "CONFLICT",
            "La primera persona de una organización debe administrarla.",
        ));
    }
    let tenant = &body.tenant_id;
    if body.replace_pending {
        withdraw_first(tx, body)?;
        return invites::write(tx, tenant, &body.administrator);
    }
    if tx.exists("SELECT 1 FROM identity_tenant WHERE tenant_id = ?", [tenant])? {
        return Err(Error::conflict(
            "CONFLICT",
            "Ya existe una organización con ese identificador.",
        )
        .on("tenant_id"));
    }
    tx.run(
        "INSERT INTO identity_tenant(tenant_id, status, created_at) VALUES (?, 'active', ?)",
        (tenant, tx.now()),
    )?;
    invites::write(tx, tenant, &body.administrator)
}

/// Only the operator who sent the first invitation can replace it, for the same person and
/// before anyone enters. Nothing here can reach a team that already works.
fn withdraw_first(tx: &Tx, body: &Onboard) -> Result<()> {
    let pending: Vec<String> = tx.values(
        "SELECT i.invite_id FROM identity_invite i
         JOIN identity_tenant t ON t.tenant_id = i.tenant_id AND t.status = 'active'
         WHERE i.tenant_id = ? AND i.created_by = ? AND i.email = ? AND i.role = 'workspace_admin'
           AND i.accepted_at IS NULL AND i.revoked_at IS NULL
           AND NOT EXISTS (SELECT 1 FROM identity_membership m WHERE m.tenant_id = i.tenant_id)",
        (&body.tenant_id, tx.principal_id()?, body.administrator.email.as_str()),
    )?;
    let [invite] = &pending[..] else {
        return Err(Error::conflict(
            "ONBOARDING_NOT_PENDING",
            "No hay una primera invitación pendiente para ese correo.",
        ));
    };
    invites::withdraw(tx, invite)?;
    let event = event("identity_invite_revoked", invite).meta("invited_tenant", &body.tenant_id);
    tx.audit(event)?;
    Ok(())
}

/// A new name for the workspace in use.
#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Rename {
    pub name: Str<1, 120>,
}
unchecked!(Rename);
