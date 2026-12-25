//! Two departments side by side, with what two other steps already found. It asks nobody and
//! says nothing of a group that only one of them has.

use std::collections::HashMap;

use rust_decimal::Decimal;
use traza_db::Actor;
use traza_kit::{Result, digest};
use traza_web::App;

use super::{Claim, unknown};
use crate::{
    observe::{Draft, Fact, FactKind, Kind, Locator, Observation, Processing},
    run::turn::{self, Outcome},
};

pub fn read(app: &App, actor: &Actor, claim: &Claim) -> Result<Outcome> {
    let [left, right] = claim.depends_on.as_slice() else { return Err(unknown("pair")) };
    let groups = |step: &str| {
        let kept = app.db.read(actor, |tx| turn::observations(tx, &claim.run, Some(step)))?;
        let kept = kept.into_iter().filter(|one| one.kind == Kind::Group);
        Ok::<_, traza_kit::Error>(
            kept.map(|one| (one.locator.record.clone(), one)).collect::<HashMap<_, _>>(),
        )
    };
    let (left, right) = (groups(left)?, groups(right)?);
    let mut pairs: Vec<(&Observation, &Observation)> =
        left.iter().filter_map(|(key, one)| Some((one, right.get(key)?))).collect();
    let size = |one: &Observation| one.number("value").unwrap_or_default();
    pairs.sort_by(|a, b| size(b.0).cmp(&size(a.0)).then_with(|| a.0.label.cmp(&b.0.label)));
    let recipe = claim.ask.text("recipe_id")?;
    let drafts: Vec<Draft> = pairs
        .iter()
        .filter_map(|(left, right)| row(recipe, left, right))
        .take(claim.ask.limits.max_rows)
        .collect();
    if drafts.is_empty() {
        return Ok(Outcome::failed("NO_COMPARABLE_GROUPS"));
    }
    Ok(Outcome::found(drafts, None).read(0, left.len() + right.len(), 0))
}

/// Both groups, when each one has a value in the same unit.
fn row(recipe: &str, left: &Observation, right: &Observation) -> Option<Draft> {
    let (first, second) = (left.fact("value")?, right.fact("value")?);
    if first.unit != second.unit {
        return None;
    }
    let (from, to) = (left.geography.as_ref()?, right.geography.as_ref()?);
    let unit = first.unit.as_deref().unwrap_or_default();
    let value =
        |field: &str, name: &str, value: Decimal| Fact::number(field, name, Some(value), unit);
    let seal = digest(&(&left.sha256, &right.sha256));
    let at = left.locator.retrieved_at.max(right.locator.retrieved_at);
    let record = format!("{recipe}:{}", left.locator.record);
    let mut locator = Locator::new("investigation-observations", &seal[..40], at, &record);
    locator.content_sha256 = Some(seal);
    let year = left.fact("year").filter(|year| year.kind == FactKind::Number)?.decimal();
    let mut draft = Draft::new(Kind::Comparison, &left.label, locator)
        .facts([
            value("left_value", &from.name, first.decimal()?),
            value("right_value", &to.name, second.decimal()?),
            Fact::text("left_name", "Primer departamento", Some(&from.name)),
            Fact::text("right_name", "Segundo departamento", Some(&to.name)),
            Fact::number("year", "Año", year, ""),
        ])
        .limits(["Son cifras de la misma fuente y el mismo año. No dicen cuál es mejor."])
        .sample(left.is_sample());
    draft.processing = Processing::Calculated;
    draft.derived_from = vec![left.observation_id.clone(), right.observation_id.clone()];
    draft.period.clone_from(&left.period);
    Some(draft)
}
