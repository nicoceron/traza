//! What each step asks. Every one goes through a reader that already exists, with the values that
//! somebody approved and nothing else: no answer of a source can add a step, a source or a query.

mod comparison;
mod directory;
pub mod purchases;
mod screening;
mod sector;
mod supplier;
pub mod survey;

use serde::Serialize;
use serde_json::Value;
use traza_db::Actor;
use traza_kit::{Error, Result, canonical};
use traza_source::capability;
use traza_web::App;

use crate::{
    capability::{Capability, Limits},
    plan::Parameters,
    run::turn::{Claim, Outcome},
};

/// One question for a reader, with the most that it may read.
#[derive(Debug, Clone)]
pub struct Ask {
    pub capability: Capability,
    pub parameters: Parameters,
    pub limits: Limits,
}

pub async fn read(app: &App, actor: &Actor, claim: &Claim) -> Result<Outcome> {
    match claim.ask.capability {
        Capability::Comparison => comparison::read(app, actor, claim),
        _ => ask(app, actor, &claim.ask).await,
    }
}

/// Asks the sources of one reader.
pub async fn ask(app: &App, actor: &Actor, ask: &Ask) -> Result<Outcome> {
    if let Some(group) = ask.capability.group() {
        capability::require(app, group)?;
    }
    match ask.capability {
        Capability::Directory => directory::read(app, ask).await,
        Capability::Screening => screening::read(app, actor, ask).await,
        Capability::Purchases if ask.parameters.contains_key("supplier") => {
            supplier::read(app, ask).await
        }
        Capability::Purchases => purchases::read(app, ask).await,
        Capability::Sector => sector::read(app, ask).await,
        Capability::Survey => survey::read(ask),
        Capability::Comparison => Err(Error::internal("a comparison needs the results of a run")),
    }
}

fn unknown(name: &str) -> Error {
    Error::internal(format!("the plan has no valid {name}"))
}

impl Ask {
    /// A question with the usual limits of its reader.
    pub fn new(capability: Capability, parameters: Value) -> Self {
        let parameters = match parameters {
            Value::Object(map) => map.into_iter().collect(),
            _ => Parameters::new(),
        };
        Self { capability, parameters, limits: capability.limits() }
    }

    fn maybe(&self, name: &str) -> Option<&str> {
        self.parameters.get(name)?.as_str()
    }

    fn text(&self, name: &str) -> Result<&str> {
        self.maybe(name).ok_or_else(|| unknown(name))
    }

    fn year(&self) -> Result<i32> {
        let year = self.parameters.get("year").and_then(Value::as_i64);
        year.and_then(|year| year.try_into().ok()).ok_or_else(|| unknown("year"))
    }

    /// Results that fit besides the first one, which says what was asked.
    fn room(&self) -> usize {
        self.limits.max_rows.saturating_sub(1)
    }
}

/// Bytes of an answer that this program put together itself.
fn size(value: &impl Serialize) -> usize {
    canonical(value).len()
}
