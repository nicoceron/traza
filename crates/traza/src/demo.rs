//! The demonstration: its own folder, made-up companies and a small team to work with.

use traza_access::local::{OWNER, TENANT, add_person};
use traza_db::Actor;
use traza_kit::Result;
use traza_web::Shared;

/// Beside the workspace of the person, never inside it.
pub const FOLDER: &str = "demostracion";

/// One person of each role, because some decisions need two and each role sees another Traza.
const TEAM: [(&str, &str, &str); 5] = [
    ("usr_marta", "Marta Ríos", "platform_admin"),
    ("usr_ana", "Ana Cárdenas", "analyst"),
    ("usr_ramiro", "Ramiro Soto", "reviewer"),
    ("usr_julia", "Julia Prada", "data_steward"),
    ("usr_vera", "Vera Quintana", "viewer"),
];

pub async fn prepare(app: &Shared) -> Result<()> {
    app.db.write(&Actor::system("setup"), |tx| {
        for (id, name, role) in TEAM {
            if !tx.exists("SELECT 1 FROM identity_principal WHERE principal_id = ?", [id])? {
                add_person(tx, id, name, role)?;
            }
        }
        Ok(())
    })?;
    // It still opens without them.
    if let Err(error) = traza_work::example(app, TENANT, [OWNER, "usr_ana"]).await {
        tracing::warn!(%error, "nothing followed in the demonstration");
    }
    Ok(())
}
