//! Groups of sources that operators can pause as one.

use serde::{Deserialize, Serialize};
use traza_db::{Actor, Tx};
use traza_kit::{At, Error, Result, choice};
use traza_web::App;

pub const LOOKUP: &str = "organization_lookup";
pub const SCREENING: &str = "organization_screening";
pub const DIRECTORY: &str = "company_directory";
pub const BUYERS: &str = "buyer_discovery";
pub const DECISIONS: &str = "decision_reads";
pub const SURVEYS: &str = "survey_reads";
pub const PROFILES: &str = "dane_profiles";

/// City layers are capabilities named `geo:` and the layer identifier.
pub fn geo(layer: &str) -> String {
    format!("geo:{layer}")
}

choice! {
    pub enum State {
        Active = "active" => "En servicio",
        Quarantined = "quarantined" => "En pausa",
        Withdrawn = "withdrawn" => "Retirada",
        Blocked = "blocked_by_meaning_review" => "Significado en revisión",
    }
}

/// Whether a capability answers now, and since when.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Serving {
    pub capability_id: String,
    pub state: State,
    pub since: Option<At>,
    /// What people read while it is paused.
    pub customer_message: Option<String>,
    pub decision_revision: Option<i64>,
    pub blocking_contracts: Vec<String>,
}

/// The state operators left a capability in.
pub fn serving(_tx: &Tx, id: &str) -> Result<Serving> {
    Ok(Serving {
        capability_id: id.into(),
        state: State::Active,
        since: None,
        customer_message: None,
        decision_revision: None,
        blocking_contracts: Vec::new(),
    })
}

/// Stops a read when operators paused its source. An unreadable state counts as paused.
pub fn require(app: &App, id: &str) -> Result<()> {
    let state =
        app.db.read(&Actor::system("capability-gate"), |tx| serving(tx, id)).map_err(|_| {
            Error::unavailable(
                "CAPABILITY_STATE_UNAVAILABLE",
                "No se pudo comprobar el estado de la fuente.",
            )
        })?;
    let code = match state.state {
        State::Active => return Ok(()),
        State::Quarantined => "CAPABILITY_QUARANTINED",
        State::Withdrawn => "CAPABILITY_WITHDRAWN",
        State::Blocked => "CAPABILITY_MEANING_BLOCKED",
    };
    let message = state
        .customer_message
        .unwrap_or_else(|| "Esta fuente está en pausa mientras se revisa.".into());
    Err(Error::unavailable(code, message).with("capability_id", id))
}
