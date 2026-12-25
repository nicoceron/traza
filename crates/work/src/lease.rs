//! Runs hold a lease while they ask the sources, so that nobody does the same twice.

use std::sync::LazyLock;

use chrono::TimeDelta;
use traza_db::Tx;
use traza_kit::{At, Error, Result};
use traza_source::usage::{self, Outcome, Refusal, Unit};

/// How long a run may take before another one takes its place.
const PATIENCE: TimeDelta = TimeDelta::minutes(5);

/// Name of this program while it is open. Only one uses a workspace at a time, so a lease with
/// another name belongs to a run that nobody will finish.
static HERE: LazyLock<String> = LazyLock::new(|| {
    let name: u64 = rand::random();
    format!("lease_{name:016x}_")
});

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Lease {
    pub token: String,
    pub until: At,
}

impl Lease {
    pub fn new(tx: &Tx) -> Self {
        Self { token: tx.id(HERE.trim_end_matches('_')), until: tx.now() + PATIENCE }
    }

    /// Whether the run that holds it may still finish.
    pub fn live(&self, now: At) -> bool {
        self.until > now && self.token.starts_with(HERE.as_str())
    }

    /// Fails when a run no longer holds this lease and must not save anything.
    pub fn holds(&self, held: Option<&Self>, now: At) -> Result<()> {
        if held.is_none_or(|held| held.token != self.token) {
            return Err(Error::conflict(
                "REPEAT_LEASE_CONFLICT",
                "Esta lectura se detuvo o la tomó otra persona.",
            ));
        }
        if self.until <= now {
            return Err(Error::conflict(
                "REPEAT_LEASE_EXPIRED",
                "Esta lectura tardó demasiado y perdió su turno.",
            ));
        }
        Ok(())
    }
}

/// Reserves the unit of a run. What a program that stopped had reserved is closed first.
pub fn admit(tx: &Tx, unit: &Unit, lease: &Lease) -> Result<Option<Refusal>> {
    usage::release(tx, unit.logical_key, Outcome::Interrupted)?;
    usage::admit(tx, unit, lease.until)
}

/// Why a run did not start, for whoever asked for it.
pub fn refused(refusal: &Refusal) -> Error {
    let mut error = Error::policy(
        refusal.code.clone(),
        "El espacio ya usó su cupo de consultas. Pide más o espera al próximo periodo.",
    );
    if let Ok(serde_json::Value::Object(details)) = serde_json::to_value(refusal) {
        for (name, value) in details {
            error = error.with(&name, value);
        }
    }
    error
}

/// A code that can be stored and shown for a run that failed.
pub fn failure(error: &Error) -> String {
    const OWN: [&str; 5] =
        ["CAPABILITY_", "WATCH_", "REPEAT_REFRESH_", "POLICY_VERSION_", "CASE_REVISION_"];
    let code = error.code();
    let known = OWN.iter().any(|start| code.starts_with(start));
    if known { code.into() } else { "SOURCE_REFRESH_FAILED".into() }
}
