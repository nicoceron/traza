//! Traza on one person's computer. Only this computer can connect, so nobody signs in.
//!
//! Some decisions need a second person. The owner can add people who share the computer and
//! switch between them; every action is recorded under the person chosen.

use http::request::Parts;
use traza_db::{Actor, Db, Tx, permissions_for};
use traza_kit::{Error, Result, canonical};
use traza_web::{App, Gate, Via, Viewer, cookie};

use crate::{bearer, connect, members, workspace};

/// The workspace of a local installation. Hosted installations use it as the first tenant.
pub const TENANT: &str = "cpdi-default";
pub const OWNER: &str = "usr_local";
/// Cookie with the person using the computer now. It is a choice, not a credential.
pub const PERSONA: &str = "traza-persona";

/// Identity rules of a local installation.
pub struct LocalGate;

impl Gate for LocalGate {
    fn identify(&self, app: &App, request: &Parts, trace: &str) -> Result<Option<Viewer>> {
        // Being on this computer is the only proof there is, so it must not be reachable from
        // another one. The state of the process is public and does not need anybody.
        let here = app.cfg.local() && app.cfg.bind.ip().is_loopback();
        if !here || request.uri.path().starts_with("/health/") {
            return Ok(None);
        }
        // A program keeps to what its key allows, even on this computer.
        if let Some(token) = bearer::sent(request)? {
            return bearer::identify(app, token, trace).map(Some);
        }
        let chosen = cookie(&request.headers, PERSONA).unwrap_or(OWNER);
        let actor = Actor::person(OWNER, Some(TENANT), trace);
        app.db.read(&actor, |tx| viewer(tx, chosen).or_else(|_| viewer(tx, OWNER))).map(Some)
    }

    fn admits(&self, app: &App, viewer: &Viewer, path: &str) -> Result<()> {
        connect::by_hand(app, viewer, path)
    }

    fn hears(&self, app: &App, viewer: &Viewer, did: &str, status: u16) {
        connect::hears(app, viewer, did, status);
    }
}

fn viewer(tx: &Tx, principal: &str) -> Result<Viewer> {
    let (person, _) = tx.member(principal)?;
    if person.principal_type != "user" {
        return Err(members::missing());
    }
    Ok(Viewer {
        name: tx.name_of(principal)?,
        principal: person.principal_id,
        tenant: person.tenant_id,
        email: None,
        workspace: workspace::given(tx, TENANT)?.unwrap_or_else(|| "Este computador".into()),
        roles: person.roles,
        permissions: person.permissions,
        via: Via::Local,
        csrf: None,
        suspended: false,
        news: None,
        through: None,
    })
}

/// Creates the workspace and its owner the first time Traza opens.
pub fn prepare(db: &Db) -> Result<()> {
    db.write(&Actor::system("setup"), |tx| {
        tx.run(
            "INSERT OR IGNORE INTO identity_tenant(tenant_id, status, created_at)
             VALUES (?, 'active', ?)",
            (TENANT, tx.now()),
        )?;
        if !tx.exists("SELECT 1 FROM identity_principal WHERE principal_id = ?", [OWNER])? {
            add_person(tx, OWNER, &system_name(), "platform_admin")?;
        }
        Ok(())
    })
}

/// Adds someone who shares this computer.
pub fn add_person(tx: &Tx, id: &str, name: &str, role: &str) -> Result<()> {
    let name = name.trim();
    if name.is_empty() || name.chars().count() > 120 {
        return Err(Error::validation(Some("name".into()), "NAME_INVALID"));
    }
    tx.run(
        "INSERT INTO identity_principal
         (principal_id, principal_type, tenant_id, roles_json, permissions_json, active, created_at)
         VALUES (?, 'user', ?, ?, ?, 1, ?)",
        (id, TENANT, canonical(&[role]), canonical(&permissions_for(&[role])?), tx.now()),
    )?;
    tx.rename_person(id, name)
}

fn system_name() -> String {
    let user = std::env::var("USER").or_else(|_| std::env::var("USERNAME")).unwrap_or_default();
    let mut letters = user.trim().chars();
    match letters.next() {
        Some(first) => first.to_uppercase().chain(letters).take(120).collect(),
        None => "Tú".into(),
    }
}
