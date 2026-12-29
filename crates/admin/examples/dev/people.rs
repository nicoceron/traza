//! People with other roles, and someone who works in another organization.

use http::request::Parts;
use traza_access::local::{LocalGate, OWNER, PERSONA, TENANT, add_person};
use traza_db::{Actor, Db, permissions_for};
use traza_kit::{Result, canonical};
use traza_web::{App, Gate, Via, Viewer, cookie};

const PEOPLE: [(&str, &str, &str); 4] = [
    ("usr_ana", "Ana Cárdenas", "analyst"),
    ("usr_ramiro", "Ramiro Soto", "reviewer"),
    ("usr_julia", "Julia Prada", "data_steward"),
    ("usr_vera", "Vera Quintana", "viewer"),
];
const ELENA: &str = "usr_elena";
const STUDIO: &str = "estudio-sol";
const ROLE: &str = "workspace_admin";
const NOBODY: &str = "nadie";

pub fn load(db: &Db) -> Result<()> {
    db.write(&Actor::person(OWNER, Some(TENANT), "sample"), |tx| {
        if tx.exists("SELECT 1 FROM identity_principal WHERE principal_id = ?", [ELENA])? {
            return Ok(());
        }
        for (id, name, role) in PEOPLE {
            add_person(tx, id, name, role)?;
        }
        tx.run(
            "INSERT INTO identity_tenant (tenant_id, status, created_at) VALUES (?, 'active', ?)",
            (STUDIO, tx.now()),
        )?;
        tx.run(
            "INSERT INTO identity_principal (principal_id, principal_type, tenant_id, roles_json,
                permissions_json, active, created_at) VALUES (?, 'user', ?, ?, ?, 1, ?)",
            (ELENA, STUDIO, canonical(&[ROLE]), canonical(&permissions_for(&[ROLE])?), tx.now()),
        )?;
        tx.run(
            "INSERT INTO identity_membership VALUES (?, ?, 'muestra', 'elena', ?, ?, 1, ?)",
            (ELENA, STUDIO, "elena@estudio.example", ROLE, tx.now()),
        )?;
        tx.rename_person(ELENA, "Elena Duque")
    })
}

/// Lets in the local people, the one from the other organization and nobody at all.
pub struct Doors;

impl Gate for Doors {
    fn identify(&self, app: &App, request: &Parts, trace: &str) -> Result<Option<Viewer>> {
        match cookie(&request.headers, PERSONA) {
            Some(NOBODY) => Ok(None),
            Some(ELENA) => Ok(Some(Viewer {
                principal: ELENA.into(),
                tenant: Some(STUDIO.into()),
                name: "Elena Duque".into(),
                email: Some("elena@estudio.example".into()),
                workspace: "Estudio Sol".into(),
                roles: vec![ROLE.into()],
                permissions: permissions_for(&[ROLE])?,
                via: Via::Local,
                csrf: None,
                suspended: false,
                news: None,
                through: None,
            })),
            _ => LocalGate.identify(app, request, trace),
        }
    }

    fn admits(&self, app: &App, viewer: &Viewer, path: &str) -> Result<()> {
        LocalGate.admits(app, viewer, path)
    }
}
