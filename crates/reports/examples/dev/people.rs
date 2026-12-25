//! People with other roles, and someone who works in another workspace of the same server. The
//! cookie `traza-persona` chooses who uses the browser.

use http::request::Parts;
use traza_access::local::{LocalGate, PERSONA, add_person};
use traza_db::{Actor, Db, Tx, permissions_for};
use traza_kit::{Result, canonical};
use traza_web::{App, Gate, Via, Viewer, cookie};

const TEAM: [(&str, &str, &str); 3] = [
    ("usr_ana", "Ana Cárdenas", "analyst"),
    ("usr_ramiro", "Ramiro Soto", "reviewer"),
    ("usr_vera", "Vera Quintana", "viewer"),
];

const OTHER: &str = "otra-empresa";
const NEIGHBOUR: (&str, &str) = ("usr_lucia", "Lucía Prado");

pub fn arrive(db: &Db) -> Result<()> {
    db.write(&Actor::system("sample"), |tx| {
        for (id, name, role) in TEAM {
            if !known(tx, id)? {
                add_person(tx, id, name, role)?;
            }
        }
        if known(tx, NEIGHBOUR.0)? {
            return Ok(());
        }
        tx.run(
            "INSERT INTO identity_tenant(tenant_id, status, created_at) VALUES (?, 'active', ?)",
            (OTHER, tx.now()),
        )?;
        let role = ["platform_admin"];
        tx.run(
            "INSERT INTO identity_principal
             (principal_id, principal_type, tenant_id, roles_json, permissions_json, active, created_at)
             VALUES (?, 'user', ?, ?, ?, 1, ?)",
            (NEIGHBOUR.0, OTHER, canonical(&role), canonical(&permissions_for(&role)?), tx.now()),
        )?;
        tx.rename_person(NEIGHBOUR.0, NEIGHBOUR.1)
    })
}

fn known(tx: &Tx, id: &str) -> Result<bool> {
    tx.exists("SELECT 1 FROM identity_principal WHERE principal_id = ?", [id])
}

/// The gate of a local installation, which also lets the neighbour into their own workspace.
pub struct Door;

impl Gate for Door {
    fn identify(&self, app: &App, request: &Parts, trace: &str) -> Result<Option<Viewer>> {
        if cookie(&request.headers, PERSONA) != Some(NEIGHBOUR.0) {
            return LocalGate.identify(app, request, trace);
        }
        let actor = Actor::person(NEIGHBOUR.0, Some(OTHER), trace);
        let (person, _) = app.db.read(&actor, |tx| tx.member(NEIGHBOUR.0))?;
        Ok(Some(Viewer {
            name: NEIGHBOUR.1.into(),
            principal: person.principal_id,
            tenant: person.tenant_id,
            email: None,
            workspace: "Otra empresa".into(),
            roles: person.roles,
            permissions: person.permissions,
            via: Via::Local,
            csrf: None,
            suspended: false,
        }))
    }

    fn admits(&self, app: &App, viewer: &Viewer, path: &str) -> Result<()> {
        LocalGate.admits(app, viewer, path)
    }
}
