//! Groups of sources that operators can pause as one.

use serde::{Deserialize, Serialize};
use traza_db::{Actor, Tx};
use traza_kit::{At, Error, Result, choice};
use traza_web::App;

use crate::{
    catalog, decision, incident,
    meaning::{self, Review},
};

pub const LOOKUP: &str = "organization_lookup";
pub const SCREENING: &str = "organization_screening";
pub const DIRECTORY: &str = "company_directory";
pub const BUYERS: &str = "buyer_discovery";
pub const DECISIONS: &str = "decision_reads";
pub const SURVEYS: &str = "survey_reads";
pub const PROFILES: &str = "dane_profiles";
pub const SPENDING: &str = "public_spending";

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
///
/// What a person decided comes first, then a rejected meaning, then a change of format that
/// nobody has reviewed. Anyone may ask, because everyone must know why a source is closed.
pub fn serving(tx: &Tx, id: &str) -> Result<Serving> {
    state(tx, id, &meaning::current(tx)?)
}

/// The state of every capability.
pub fn all(tx: &Tx) -> Result<Vec<Serving>> {
    let reviews = meaning::current(tx)?;
    catalog::ALL.iter().map(|binding| state(tx, &binding.capability_id, &reviews)).collect()
}

fn state(tx: &Tx, id: &str, reviews: &[Review]) -> Result<Serving> {
    // City layers grow with each installation, so one this list does not name still opens.
    if catalog::find(id).is_none() && catalog::layer_of(id).is_none() {
        return Err(unknown());
    }
    let decision = decision::latest(tx, id, None)?;
    let blocking = meaning::blocking(reviews, id);
    let mut serving = Serving {
        capability_id: id.into(),
        state: State::Active,
        since: decision.as_ref().map(|decision| decision.decided_at),
        customer_message: None,
        decision_revision: decision.as_ref().map(|decision| decision.revision),
        blocking_contracts: blocking.iter().map(|review| review.mapping_id.clone()).collect(),
    };
    if let Some(decision) = decision.filter(|decision| decision.state != State::Active) {
        serving.state = decision.state;
        serving.customer_message = Some(decision.customer_message);
    } else if let Some(since) = blocking.iter().map(|review| review.decided_at).max() {
        serving.state = State::Blocked;
        serving.since = Some(since);
        serving.customer_message = Some(
            "Temporalmente fuera de servicio mientras se revisa el significado de sus datos."
                .into(),
        );
    } else {
        let open = incident::active(tx, id)?;
        if let Some(since) = open.iter().map(|item| item.incident.recorded_at).min() {
            serving.state = State::Quarantined;
            serving.since = Some(since);
            serving.customer_message =
                open.first().map(|item| incident::message(&item.latest_observation));
        }
    }
    Ok(serving)
}

pub(crate) fn unknown() -> Error {
    Error::missing("CAPABILITY_NOT_FOUND", "Esa fuente no existe.")
}

/// Stops a read when operators paused its source. An unreadable state counts as paused.
///
/// Call it before reading and again before using the answer, so a pause that arrives while the
/// source is answering also counts. Nothing is remembered between calls.
pub fn require(app: &App, id: &str) -> Result<()> {
    let state =
        app.db.read(&Actor::system("capability-gate"), |tx| serving(tx, id)).map_err(|error| {
            tracing::error!(%error, capability = id, "source state unreadable");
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
