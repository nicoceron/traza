//! What each step asks. Every one goes through a reader that already exists, with the values of
//! the approved plan and nothing else: no answer of a source can add a step, a source or a query.

mod comparison;
mod directory;
mod purchases;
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
    capability::Capability,
    run::turn::{Claim, Outcome},
};

pub async fn read(app: &App, actor: &Actor, claim: &Claim) -> Result<Outcome> {
    if let Some(group) = claim.capability.group() {
        capability::require(app, group)?;
    }
    match claim.capability {
        Capability::Directory => directory::read(app, claim).await,
        Capability::Screening => screening::read(app, claim).await,
        Capability::Purchases if claim.parameters.contains_key("supplier") => {
            supplier::read(app, claim).await
        }
        Capability::Purchases => purchases::read(app, claim).await,
        Capability::Sector => sector::read(app, claim).await,
        Capability::Survey => survey::read(claim),
        Capability::Comparison => comparison::read(app, actor, claim),
    }
}

fn unknown(name: &str) -> Error {
    Error::internal(format!("the plan has no valid {name}"))
}

impl Claim {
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
