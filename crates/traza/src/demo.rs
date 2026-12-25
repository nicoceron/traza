//! The demonstration: its own folder, made-up companies and someone else to decide with.

use traza_access::local::add_person;
use traza_db::Actor;
use traza_kit::Result;
use traza_web::App;

/// Beside the workspace of the person, never inside it.
pub const FOLDER: &str = "demostracion";

const SECOND: (&str, &str) = ("usr_marta", "Marta Ríos");

/// Adds a second person, because some decisions need two.
pub fn prepare(app: &App) -> Result<()> {
    app.db.write(&Actor::system("setup"), |tx| {
        if tx.exists("SELECT 1 FROM identity_principal WHERE principal_id = ?", [SECOND.0])? {
            return Ok(());
        }
        add_person(tx, SECOND.0, SECOND.1, "platform_admin")
    })
}
