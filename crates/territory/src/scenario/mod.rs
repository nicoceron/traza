//! Business scenarios: a formula, numbers with their origin, and a result that is never an
//! observation or a forecast.

pub mod api;
mod compare;
mod evaluate;
mod exact;
mod model;
pub mod work;

pub use compare::{Difference, Reason, difference};
pub use evaluate::{Evaluation, Swing, evaluate};
pub use exact::{Amount, Exact};
pub use model::{
    AreaBasis, Bounds, Cost, CostKind, Input, Key, Needed, Origin, Scenario, Schema, Scope,
    TaxBasis, Template, Unit,
};

/// Kind of a saved result, which says how to draw it.
pub const RESULT: &str = "scenario-result/1";
