//! Parts of Traza that only some plans have.

use traza_db::Tx;
use traza_kit::{Error, Result};
use traza_web::Caller;

use super::{Allowance, Measure, Plan, Product, allowance, plans};

/// Whether the workspace of `caller` has a part of Traza. Links to it ask this first.
pub fn opens(caller: &Caller, product: Product) -> bool {
    caller.read(|tx| Ok(allowance(tx)?.includes(product))).unwrap_or(false)
}

/// Fails when the workspace does not have a part of Traza.
pub fn product(tx: &Tx, product: Product) -> Result<()> {
    let has = allowance(tx)?;
    if has.includes(product) {
        return Ok(());
    }
    if !plans().sold(product) {
        return Err(Error::forbidden(
            "PRODUCT_NOT_OPEN",
            "Esta parte de Traza todavía no está abierta en el servicio.",
        ));
    }
    Err(without(has, "esta parte", |plan| plan.includes(product)))
}

/// Fails when signed notices do not go to other programs.
pub fn notices(tx: &Tx) -> Result<()> {
    let has = allowance(tx)?;
    if has.notices() {
        return Ok(());
    }
    Err(without(has, "avisos automáticos a otros programas", |plan| plan.notices))
}

/// Fails when no other program can ask Traza. One that can and has used its month may still
/// create or change its keys.
pub(crate) fn programs(tx: &Tx) -> Result<()> {
    let has = allowance(tx)?;
    if has.most(Measure::Calls) != Some(0) {
        return Ok(());
    }
    Err(without(has, "claves para otros programas", |plan| plan.most(Measure::Calls) > 0))
}

/// Fails when people cannot connect an assistant of their own.
pub(crate) fn assistant(tx: &Tx) -> Result<()> {
    let has = allowance(tx)?;
    if has.assistant() {
        return Ok(());
    }
    Err(without(has, "la conexión con asistentes de IA", |plan| plan.assistant))
}

/// Why something is not there, and the first plan that has it.
pub(super) fn without(has: Allowance, part: &str, comes: impl Fn(&Plan) -> bool) -> Error {
    let message = match has {
        Allowance::Plan(plan) => {
            let first = plans().first(comes);
            let first = first.map(|other| format!(" Eso empieza en el plan {}.", other.name));
            format!("El plan {} no incluye {part}.{}", plan.name, first.unwrap_or_default())
        }
        Allowance::Visitor => "Para esto necesitas una cuenta con un plan.".into(),
        _ => "Para esto necesitas un plan. Todo lo guardado se puede seguir leyendo.".into(),
    };
    Error::forbidden("PLAN_WITHOUT_PART", message)
}
